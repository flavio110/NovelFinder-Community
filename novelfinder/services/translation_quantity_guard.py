"""High-confidence quantity checks for numeric magnitudes in translations.

This guard compares explicit scaled quantities. It does not claim to prove
general semantic equivalence; ambiguous units remain for the normal review path.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, getcontext, localcontext
import re
import unicodedata


_SCALE_VALUES = {
    "百": Decimal(100),
    "千": Decimal(1_000),
    "万": Decimal(10_000),
    "萬": Decimal(10_000),
    "亿": Decimal(100_000_000),
    "億": Decimal(100_000_000),
    "兆": Decimal(1_000_000_000_000),
    "万亿": Decimal(1_000_000_000_000),
    "萬億": Decimal(1_000_000_000_000),
    # Chinese compound large units are multipliers when attached to Arabic
    # digits (e.g. 4千万 = 40,000,000). Keep the longer alternatives ahead of
    # 千/万 in _SCALE_PATTERN so 6亿4千万 is read as 640,000,000.
    "千万": Decimal(10_000_000),
    "千萬": Decimal(10_000_000),
    "hundred": Decimal(100),
    "thousand": Decimal(1_000),
    "thousands": Decimal(1_000),
    "mil": Decimal(1_000),
    "milhar": Decimal(1_000),
    "milhares": Decimal(1_000),
    "million": Decimal(1_000_000),
    "millardo": Decimal(1_000_000_000),
    "millardos": Decimal(1_000_000_000),
    "milliard": Decimal(1_000_000_000),
    "milliards": Decimal(1_000_000_000),
    "millions": Decimal(1_000_000),
    "milhao": Decimal(1_000_000),
    "milhoes": Decimal(1_000_000),
    "millon": Decimal(1_000_000),
    "millones": Decimal(1_000_000),
    "billion": Decimal(1_000_000_000),
    "billions": Decimal(1_000_000_000),
    "bilhao": Decimal(1_000_000_000),
    "bilhoes": Decimal(1_000_000_000),
    "billon": Decimal(1_000_000_000),
    "billones": Decimal(1_000_000_000),
    "trillion": Decimal(1_000_000_000_000),
    "trillon": Decimal(1_000_000_000_000),
    "trillions": Decimal(1_000_000_000_000),
    "trilhao": Decimal(1_000_000_000_000),
    "trilhoes": Decimal(1_000_000_000_000),
    "trillones": Decimal(1_000_000_000_000),
}
_SCALE_PATTERN = "|".join(
    re.escape(value) for value in sorted(_SCALE_VALUES, key=len, reverse=True)
)
_ARABIC_SCALED = re.compile(
    rf"(?P<number>\d+(?:[.,]\d+)*)(?P<space>\s*)"
    rf"(?P<approx>上下|左右|多|余|餘|几|幾|约|約|近|来|來)?"
    rf"(?P<scale>{_SCALE_PATTERN})(?=$|[^a-z]|(?<=[百千万萬亿億兆]))",
    re.IGNORECASE,
)
_ARABIC_CHINESE_APPROX_UNSCALED = re.compile(
    r"(?<![\d.,])(?P<number>\d+(?:[.,]\d+)*)(?P<approx>多|余|餘)(?!\d)"
)
_ARABIC_CLASSIFIED_SCALED = re.compile(
    r"(?P<number>\d+(?:[.,]\d+)*)(?:个|個)"
    r"(?P<scale>万亿|萬億|亿|億|万|萬)"
)
_ARABIC_CHINESE_SHORT_SCALE = re.compile(
    r"(?P<number>\d+(?:[.,]\d+)?)(?P<scale>[万萬])(?P<tail>[\d\u4e00\u4e8c\u4e24\u5169\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d])(?![\u4e2a\u500b](?:\u6708|\u661f\u671f|\u5c0f\u65f6|\u5c0f\u6642|\u4eba))"
    r"(?=$|[\s,，.。!！?？;；:]|\u773c\u775b\u90fd\u4e0d\u7728|多|余|餘|左右|上下|几|幾|约|約|近|来|來|亩|畝|斤|元|块|塊|银票|銀票|银子|銀子|钱|錢|人|名|个|個|户|戶|份|件|张|張)"
    r"(?![.,]\d{3}(?:\D|$))"
)
_ARABIC_CHINESE_COUNTED = re.compile(
    r"(?P<number>\d+(?:[.,]\d+)*)(?P<approx>多|余|餘)?"
    r"(?P<counter>羽林军|羽林軍|亲兵|親兵|士兵|壮汉|人|名|"
    r"大老爷们儿|大老爺們兒|老爷们儿|老爺們兒|男的|女的|"
    r"个(?=人|护卫|護衛|亲兵|親兵|士兵|羽林军|羽林軍|壮汉|大老爷们儿|大老爺們兒|老爷们儿|老爺們兒|男的|女的|[项項]目[负負][责責]人)|"
    r"個(?=人|护卫|護衛|亲兵|親兵|士兵|羽林军|羽林軍|壮汉|大老爷们儿|大老爺們兒|老爷们儿|老爺們兒|男的|女的|[项項]目[负負][责責]人))"
)
_ARABIC_CHINESE_OBJECT_COUNTED = re.compile(
    r"(?P<number>\d+(?:[.,]\d+)*)(?P<space>\s*)颗"
)
_PROJECT_LEADER_PT = '\\b(?:diretor(?:es)?|responsavel|responsaveis)(?=\\s+(?:de|por|pelos?)\\s+projetos?\\b)'
_ARABIC_PERSON_COUNTED = re.compile(
    r"(?P<number>\d+(?:[.,]\d+)*)(?P<space>\s*)(?P<counter>people\b|persons?\b|pessoas?\b|homem\b|homens\b|mulheres?\b|soldados?\b|guardas?\b|soldiers?\b|guards?\b|troops?\b|men\b|women\b|matrons?\b|attendants?\b|servants?\b|agentes?\b|criminosos?\b|funcionarios?\b|"
    + _PROJECT_LEADER_PT + r")"
)
_WORD_PERSON_UNIT = re.compile(
    r"\b(?:people|persons?|pessoas?|homem|homens|mulheres?|soldados?|guardas?|soldiers?|guards?|troops?|men|women|matrons?|attendants?|servants?|agentes?|criminosos?|funcionarios?)\b"
    + r"|" + _PROJECT_LEADER_PT
)
_CHINESE_RUN = re.compile(r"[零〇一二两兩三四五六七八九十百千万萬亿億兆几幾点點]+")
_CHINESE_APPROX_SCALED = re.compile(
    r"(?P<number>[零〇一二两兩三四五六七八九十百千]+)"
    r"(?P<approx>多|余|餘|左右|上下|几|幾)"
    r"(?P<scale>万亿|萬億|亿|億|万|萬|兆)"
)
_CHINESE_COMPOUND_SCALED = re.compile(
    r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾])"
    r"(?P<coefficient>百|千)(?P<scale>万|萬|亿|億)"
    r"(?![零〇一二两兩三四五六七八九十百千万萬亿億几幾数數])"
)
_CHINESE_TEENS_SCALED = re.compile(
    r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾数數])"
    r"(?P<number>[一二两兩三四五六七八九]?十)几"
    r"(?P<scale>万亿|萬億|亿|億|万|萬|兆)"
    r"(?![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾数數])"
)
_CHINESE_CLASSIFIED_SCALED = re.compile(
    r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾数數])"
    r"(?P<number>[零〇一二两兩三四五六七八九十百千]+)"
    r"[个個](?P<approx>多|余|餘)?(?P<scale>[万萬亿億])"
    r"(?![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾数數])"
)
_CHINESE_PERSON_COUNTED = re.compile(
    r"(?P<number>[零〇一二两兩三四五六七八九十百千几幾]+)"
    r"(?P<counter>号人|號人|个人|個人|人|名|位(?=姐姐|姊姊|姑娘|女子|男人|女人|士兵)|"
    r"个(?=人|男人|女人|护卫|護衛|羽林军|羽林軍|亲兵|親兵|士兵|嬷嬷|嬤嬤|大老爷们儿|大老爺們兒|老爷们儿|老爺們兒|男的|女的|[项項]目[负負][责責]人)|"
    r"個(?=人|男人|女人|护卫|護衛|羽林军|羽林軍|亲兵|親兵|士兵|嬷嬷|嬤嬤|大老爷们儿|大老爺們兒|老爷们儿|老爺們兒|男的|女的|[项項]目[负負][责責]人)|"
    r"大老爷们儿|大老爺們兒|老爷们儿|老爺們兒|男的|女的)"
)
_CHINESE_HYBRID_PERSON_COUNTED = re.compile(
    r"[几幾](?P<number>\d+)(?P<counter>号人|號人|个人|個人|人|名)"
)
_CHINESE_GROUP_COUNTED = re.compile(
    r"(?:你们|妳们|咱们|咱們|我们|我們|他们|她们)"
    r"(?P<number>[零〇一二两兩三四五六七八九十])(?P<counter>个|個|位|人)"
)
_CHINESE_PAIR_PRONOUN = re.compile(r"你俩|妳俩|咱俩|咱倆|你们俩|妳们俩|咱们俩|咱們俩")
_ARABIC_CHINESE_APPROX_JIN = re.compile(
    r"(?<![0-9.,])(?P<number>\d+(?:[.,]\d+)*)(?P<approx>多|余|餘)(?P<unit>斤)"
)
_ARABIC_MEASURED = re.compile(
    r"(?P<number>\d+(?:[.,]\d+)*)(?P<space>\s*)"
    r"(?:个|個)?(?P<unit>人民币|人民幣|美元|美金|欧元|歐元|英镑|英鎊|日元|港元|港币|港幣|"
    r"积分|積分|分钟|分鐘|小时|小時|分(?!钟|鐘|钱|錢)|元|圆|圓|块|塊|斤|亩|畝|公顷|公頃|公斤|千克|吨|噸|磅|倍|"
    r"rmb|cny|usd|eur|gbp|jpy|hkd|brl|yuan(?:s|es)?|dollars?|euros?|"
    r"points?|pontos?|minutes?|minutos?|hours?|horas?|centavos?|cents?|"
    r"pounds?|yen|jins?|mu|kg|kilograms?|tons?|tonnes?|hectares?|reais?|times?|folds?|vez(?:es)?|x|refei(?:cao|coes)|r\$|\$|€|£)"
    r"(?=$|[^a-z])",
    re.IGNORECASE,
)
_CHINESE_MEASURED = re.compile(
    r"(?P<number>[零〇一二两兩三四五六七八九十百千半]+)"
    r"(?:个|個)?"
    r"(?P<unit>积分|積分|分钟|分鐘|小时|小時|分钱|分錢|分(?!钟|鐘|钱|錢)|斤|亩|畝|元|圆|圓|块钱|塊錢|块|塊|钱|錢|公顷|公頃|公斤|千克|吨|噸|磅|倍|回|次|遍|顿|眼|个月|個月|季|种|種)"
)
_WORD_MEASURED_UNIT = re.compile(
    r"\b(?:yuan(?:s|es)?|dollars?|euros?|pounds?|yen|jins?|mu|kg|months?|mes(?:es)?|minutes?|minutos?|hours?|horas?|centavos?|cents?|"
    r"points?|pontos?|kilograms?|tons?|tonnes?|hectares?|reais?|rmb|cny|usd|eur|gbp|jpy|hkd|brl|times?|folds?|vez(?:es)?|refei(?:cao|coes)|"
     r"kinds?|types?|varieties?|tipos?|variedades?|meals?|seasons?)\b"
    r"|人民币|人民幣|美元|美金|欧元|歐元|英镑|英鎊|日元|港元|港币|港幣|"
    r"积分|積分|分钟|分鐘|小时|小時|分(?!钟|鐘)|船员|船員|元|圆|圓|块|塊|斤|亩|畝|公斤|千克|吨|噸|磅|€|£|\$|tripulantes?|crew",
    re.IGNORECASE,
)
_WORD_PERSON_PRONOUN_COUNTED = re.compile(
    r"\b(?:voc[eê]s?|n[oó]s|we|you)\s+"
    r"(?P<number>zero|one|um|uma|two|dois|duas|three|tr[eê]s|four|quatro|"
    r"five|cinco|six|seis|seven|sete|eight|oito|nine|nove|ten|dez|"
    r"eleven|onze|twelve|doze|thirteen|treze|fourteen|quatorze|quatorze|"
    r"fifteen|quinze|sixteen|dezesseis|seventeen|dezessete|eighteen|dezoito|"
    r"nineteen|dezenove|twenty|vinte|thirty|trinta|forty|quarenta|"
    r"fifty|cinquenta|sixty|sessenta|seventy|setenta|eighty|oitenta|"
    r"ninety|noventa)\b"
)
_CHINESE_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "兩": 2,
    "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CHINESE_SMALL_UNITS = {"十": 10, "百": 100, "千": 1_000}
_CHINESE_BIG_UNITS = {
    "万": Decimal(10_000), "萬": Decimal(10_000),
    "亿": Decimal(100_000_000), "億": Decimal(100_000_000),
    "兆": Decimal(1_000_000_000_000),
}
_CHINESE_SCALE_MARKERS = ("万亿", "萬億", "亿", "億", "万", "萬", "兆", "千")
_WORD_TOKEN = re.compile(r"[a-z]+")
_WORD_VALUES = {
    # Spanish forms are folded without accents by _fold().
    "un": 1, "uno": 1, "una": 1, "dos": 2, "cuatro": 4,
    "ocho": 8, "nueve": 9, "once": 11, "doce": 12, "trece": 13,
    "quince": 15, "dieciseis": 16, "diecisiete": 17,
    "dieciocho": 18, "diecinueve": 19, "veinte": 20,
    "veintiuno": 21, "veintidos": 22, "veintitres": 23,
    "veinticuatro": 24, "veinticinco": 25, "veintiseis": 26,
    "veintisiete": 27, "veintiocho": 28, "veintinueve": 29,
    "treinta": 30, "cuarenta": 40, "cincuenta": 50,
    "sesenta": 60, "setenta": 70, "ochenta": 80, "cien": 100,
    "ciento": 100, "doscientos": 200, "trescientos": 300,
    "cuatrocientos": 400, "quinientos": 500, "seiscientos": 600,
    "setecientos": 700, "ochocientos": 800, "novecientos": 900,
    "zero": 0, "one": 1, "um": 1, "uma": 1, "twice": 2,
    "both": 2,
    "two": 2, "dois": 2, "duas": 2,
    "three": 3, "tres": 3,
    "four": 4, "quatro": 4,
    "five": 5, "cinco": 5,
    "six": 6, "seis": 6,
    "seven": 7, "sete": 7,
    "eight": 8, "oito": 8,
    "nine": 9, "nove": 9,
    "ten": 10, "dez": 10, "dezena": 10, "dezenas": 10,
    "eleven": 11, "onze": 11,
    "twelve": 12, "doze": 12,
    "thirteen": 13, "treze": 13,
    "fourteen": 14, "catorze": 14, "quatorze": 14,
    "fifteen": 15, "quinze": 15,
    "sixteen": 16, "dezesseis": 16,
    "seventeen": 17, "dezessete": 17,
    "eighteen": 18, "dezoito": 18,
    "nineteen": 19, "dezenove": 19,
    "twenty": 20, "vinte": 20,
    "thirty": 30, "trinta": 30,
    "forty": 40, "quarenta": 40,
    "fifty": 50, "cinquenta": 50,
    "sixty": 60, "sessenta": 60,
    "seventy": 70, "setenta": 70,
    "eighty": 80, "oitenta": 80,
    "ninety": 90, "noventa": 90,
    "cem": 100, "cento": 100, "centena": 100, "centenas": 100,
    "duzentos": 200, "trezentos": 300, "quatrocentos": 400,
    "quinhentos": 500, "seiscentos": 600, "setecentos": 700,
    "oitocentos": 800, "novecentos": 900,
}
_WORD_CONNECTORS = {"and", "e", "a", "an", "de"}
_WORD_HALVES = {"half", "meio", "meia"}
_UNIT_RULES = (
    ("PERSON", re.compile(r"个人|壮汉|護衛|护卫|親兵|亲兵|羽林军|羽林軍|士兵|船员|船員|嬷嬷|嬤嬤|大老爷们儿|大老爺們兒|老爷们儿|老爺們兒|男的|女的|人|名|people|persons?|pessoas?|homem|homens|mulheres?|tripulantes?|crew|soldados?|guardas?|soldiers?|guards?|troops?|men|women|matrons?|attendants?|servants?|\bagentes?\b|\bcriminosos?\b|\bfuncionarios?\b|voces?|nos|we|you|你们|妳们|咱们|咱們|我们|我們|他们|她们|你俩|妳俩|咱俩|咱倆")),
    ("CNY_CENT", re.compile(r"分钱|分錢|\bcentavos?\b|\bcents?\b")),
    ("CNY", re.compile(r"人民币|人民幣|rmb|cny|yuan(?:s|es)?|元|圆|圓|块|塊")),
    ("USD", re.compile(r"美元|美金|usd|dollars?|\bdolar(?:es)?\b|\$")),
    ("EUR", re.compile(r"欧元|eur|euros?|€")),
    ("GBP", re.compile(r"英镑|gbp|pounds?\s+sterling|\bsterling\b|£")),
    ("JPY", re.compile(r"日元|jpy|yen|ienes?")),
    ("HKD", re.compile(r"港元|港币|hkd")),
    ("BRL", re.compile(r"brl|reais?|\br\$")),
    ("JIN", re.compile(r"斤|\bjins?\b")),
    ("MU", re.compile(r"亩|\bmu\b")),
    ("KG", re.compile(r"公斤|千克|\bkg\b|kilograms?")),
    # "pound(s)" alone is ambiguous between mass and currency; leave it unclassified.
    ("LB", re.compile(r"磅|\blbs?\b")),
    ("TON", re.compile(r"吨|tons?|tonnes?")),
    ("HECTARE", re.compile(r"公顷|hectares?")),
    ("POINT", re.compile(r"积分|積分|\bpoints?\b|\bpontos?\b|分(?!钟|鐘|钱|錢)")),
    ("MINUTE", re.compile(r"分钟|分鐘|\bminutes?\b|\bminutos?\b")),
    ("HOUR", re.compile(r"小时|小時|\bhours?\b|\bhoras?\b")),
    ("MEAL", re.compile(r"顿|餐|meals?|refei(?:cao|coes)\b")),
)


@dataclass(frozen=True, slots=True)
class _Quantity:
    value: Decimal
    unit: str | None
    start: int
    end: int
    optional_reference: bool = False


def _fold(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return "".join(
        char for char in unicodedata.normalize("NFKD", normalized)
        if not unicodedata.combining(char)
    )


def _decimal_add_exact(left: Decimal, right: Decimal) -> Decimal:
    left_tuple, right_tuple = left.as_tuple(), right.as_tuple()
    common_exponent = min(left_tuple.exponent, right_tuple.exponent)
    precision = max(
        len(left_tuple.digits) + left_tuple.exponent - common_exponent,
        len(right_tuple.digits) + right_tuple.exponent - common_exponent,
    ) + 1
    if precision <= getcontext().prec:
        return left + right
    with localcontext() as context:
        context.prec = max(context.prec, precision)
        return left + right


def _decimal_multiply_exact(left: Decimal, right: Decimal) -> Decimal:
    precision = len(left.as_tuple().digits) + len(right.as_tuple().digits)
    if precision <= getcontext().prec:
        return left * right
    with localcontext() as context:
        context.prec = max(context.prec, precision)
        return left * right


def _decimal_shift(value: Decimal, exponent_delta: int) -> Decimal:
    parts = value.as_tuple()
    return Decimal((parts.sign, parts.digits, parts.exponent + exponent_delta))


def _decimal_normalize_exact(value: Decimal) -> Decimal:
    if len(value.as_tuple().digits) <= getcontext().prec:
        return value.normalize()
    with localcontext() as context:
        context.prec = max(context.prec, len(value.as_tuple().digits))
        return value.normalize(context)


def _decimal_number(raw: str) -> Decimal | None:
    value = str(raw or "").replace(" ", "")
    if not value:
        return None
    if "," in value and "." in value:
        if value.rfind(",") > value.rfind("."):
            value = value.replace(".", "").replace(",", ".")
        else:
            value = value.replace(",", "")
    elif "," in value or "." in value:
        separator = "," if "," in value else "."
        pieces = value.split(separator)
        if len(pieces) > 2:
            if all(len(piece) == 3 for piece in pieces[1:]):
                value = "".join(pieces)
            else:
                return None
        elif len(pieces) == 2 and len(pieces[1]) == 3:
            value = "".join(pieces)
        else:
            value = value.replace(separator, ".")
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def _expand_chinese_short_amount(text: str) -> str:
    """Expand the omitted final unit in explicit 千/万 amounts, never 零."""
    match = re.fullmatch(
        r"[零〇一二两兩三四五六七八九十百千万萬亿億兆]+"
        r"(?P<scale>[千万萬])[一二两兩三四五六七八九]",
        text,
    )
    if match is None:
        return text
    return text + ("百" if match.group("scale") == "千" else "千")


def _chinese_integer(text: str) -> Decimal | None:
    if text == "半":
        return Decimal("0.5")
    text = _expand_chinese_short_amount(text)
    total = Decimal(0)
    section = Decimal(0)
    number = Decimal(0)
    index = 0
    while index < len(text):
        if text.startswith("万亿", index) or text.startswith("萬億", index):
            section = _decimal_add_exact(section, number)
            total = _decimal_add_exact(
                total, _decimal_multiply_exact(section or Decimal(1), Decimal(1_000_000_000_000))
            )
            section = Decimal(0)
            number = Decimal(0)
            index += 2
            continue
        char = text[index]
        if char in _CHINESE_DIGITS:
            number = Decimal(_CHINESE_DIGITS[char])
        elif char in _CHINESE_SMALL_UNITS:
            section = _decimal_add_exact(
                section, _decimal_multiply_exact(number or Decimal(1), Decimal(_CHINESE_SMALL_UNITS[char]))
            )
            number = Decimal(0)
        elif char in _CHINESE_BIG_UNITS:
            section = _decimal_add_exact(section, number)
            number = Decimal(0)
            total = _decimal_add_exact(
                total, _decimal_multiply_exact(section or Decimal(1), _CHINESE_BIG_UNITS[char])
            )
            section = Decimal(0)
        else:
            return None
        index += 1
    return _decimal_add_exact(_decimal_add_exact(total, section), number)


def _chinese_scaled_value(text: str) -> Decimal | None:
    if text in {"千亿", "千億"}:
        return _chinese_integer(text)
    if text in {"几万", "幾萬"}:
        # 几万 is an approximate lower-bound magnitude: several ten-thousands.
        return Decimal(10_000)

    decimal_match = re.fullmatch(
        r"(?P<whole>[零〇一二两兩三四五六七八九十百千]+)[点點]"
        r"(?P<fraction>[零〇一二两兩三四五六七八九]+)"
        r"(?P<scale>万亿|萬億|亿|億|万|萬|兆)",
        text,
    )
    if decimal_match:
        whole = _chinese_integer(decimal_match.group("whole"))
        fraction_digits = "".join(
            str(_CHINESE_DIGITS[char]) for char in decimal_match.group("fraction")
        )
        scale = _SCALE_VALUES[decimal_match.group("scale")]
        if whole is None:
            return None
        decimal = Decimal(f"{whole}.{fraction_digits}")
        return _decimal_multiply_exact(decimal, scale)

    first_scale = min(
        (text.find(marker) for marker in _CHINESE_SCALE_MARKERS if marker in text),
        default=-1,
    )
    if first_scale < 0:
        return None
    prefix = text[:first_scale]
    if not any(char in _CHINESE_DIGITS or char in _CHINESE_SMALL_UNITS for char in prefix):
        return None
    return _chinese_integer(text)


def _word_number(tokens: list[str]) -> Decimal | None:
    value = Decimal(0)
    has_number = False
    for token in tokens:
        if token in _WORD_VALUES:
            value = _decimal_add_exact(value, Decimal(_WORD_VALUES[token]))
            has_number = True
        elif token == "hundred":
            value = _decimal_multiply_exact(max(value, Decimal(1)), Decimal(100))
            has_number = True
        elif token in _WORD_HALVES:
            value = _decimal_add_exact(value, Decimal("0.5"))
            has_number = True
        elif token in _WORD_CONNECTORS:
            continue
        else:
            return None
    return value if has_number else None



def _mask_indefinite_pt_counts(folded: str) -> str:
    """Do not turn unqualified 'centenas de milhares' into exact 100,000."""
    chars = list(folded)
    for match in re.finditer(r"\bcentenas\s+de\s+milhares\b", folded):
        preceding = re.search(r"(\d+(?:[.,]\d+)*|[a-z]+)\s*$", folded[:match.start()])
        if preceding:
            token = preceding.group(1)
            if token[0].isdigit() or token in _WORD_VALUES or token in _SCALE_VALUES:
                continue
        chars[match.start():match.end()] = " " * (match.end() - match.start())
    return "".join(chars)


# These are semantic classes, not invented point estimates. Their spans are
# consumed only once when Chinese and Portuguese express the same uncertainty.
_VAGUE_SOURCE_PATTERNS = (
    ("tens_or_hundreds", re.compile(r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾])几十几百(?![0-9零〇一二两兩三四五六七八九十百千万萬亿億])|(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾])幾十幾百(?![0-9零〇一二两兩三四五六七八九十百千万萬亿億])")),
    ("hundreds_of_millions", re.compile(r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾])[几幾](?:个|個)?[亿億][几幾](?:个|個)?[亿億](?![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾])")),
    ("hundreds_or_thousands", re.compile(r"(?<![零〇一二两兩三四五六七八九十百千万萬亿億几幾])几百几千(?![零〇一二两兩三四五六七八九十百千万萬亿億])|(?<![零〇一二两兩三四五六七八九十百千万萬亿億几幾])幾百幾千(?![零〇一二两兩三四五六七八九十百千万萬亿億])")),
    ("range_100k_200k", re.compile(r"(?<![零〇一二两兩三四五六七八九十百千万萬亿億])十几二十万(?![零〇一二两兩三四五六七八九十百千万萬亿億])|(?<![零〇一二两兩三四五六七八九十百千万萬亿億])十幾二十萬(?![零〇一二两兩三四五六七八九十百千万萬亿億])")),
    ("tens_of_thousands", re.compile(r"(?<![零〇一二两兩三四五六七八九十百千万萬亿億几幾])几万(?![零〇一二两兩三四五六七八九十百千万萬亿億])|(?<![零〇一二两兩三四五六七八九十百千万萬亿億几幾])幾萬(?![零〇一二两兩三四五六七八九十百千万萬亿億])")),
    ("ten_million_class", re.compile(r"千万级|千萬級")),
    ("over_ten_million", re.compile(r"上千万|上千萬")),
    ("near_thousand", re.compile(r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾])千八百(?![0-9零〇一二两兩三四五六七八九十百千万萬亿億])")),
    ("over_thousand", re.compile(r"上千(?=件)")),
    ("tens_of_millions", re.compile(r"[几幾]千[万萬]")),
    ("millions", re.compile(r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億])好?[几幾]百[万萬]")),
    ("hundreds_of_millions", re.compile(r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億几幾])好?[几幾](?:个|個)?[亿億]")),
    ("thousands", re.compile(r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億])好?[几幾]千(?![0-9零〇一二两兩三四五六七八九十百千万萬亿億])")),
    ("hundreds", re.compile(r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億])好?[几幾]百(?![0-9零〇一二两兩三四五六七八九十百千万萬亿億])")),
    ("thousands", re.compile(r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億])[数數]千(?![0-9零〇一二两兩三四五六七八九十百千万萬亿億])")),
)
_VAGUE_TARGET_PATTERNS = (
    ("tens_or_hundreds", re.compile(r"\bdezenas\s+(?:ou|or)\s+centenas(?:\s+de)?\b")),
    ("hundreds_or_thousands", re.compile(r"\b(?:algumas?\s+)?centenas\s+(?:ou|or)\s+milhares\b")),
    ("range_100k_200k", re.compile(r"\b(?:de\s+)?100\s+(?:a|ate|ou)\s+200\s+mil\b")),
    ("tens_of_thousands", re.compile(r"\bdezenas\s+de\s+milhares\b")),
    ("ten_million_class", re.compile(r"\b(?:na\s+faixa\s+de|no\s+nivel\s+de|classe\s+de)\s+(?:10|dez)\s+milhoes\b")),
    ("over_ten_million", re.compile(r"\b(?:mais\s+de|acima\s+de|superior\s+a)\s+(?:10|dez)\s+milhoes\b")),
    ("near_thousand", re.compile(
        r"\b(?:uns|cerca de|por volta de|aproximadamente)\s+"
        r"(?:800|oitocentos)\s+(?:a|ou|ate)\s+(?:1[.]000|1000|1\s+mil|mil)\b"
    )),
    ("over_thousand", re.compile(
        r"\b(?:ao menos|pelo menos|no minimo|mais de)\s+(?:1[.]000|1000|1\s+mil|mil)\b"
    )),
    ("tens_of_millions", re.compile(r"\bdezenas\s+de\s+milhoes\b")),
    ("hundreds_of_millions", re.compile(r"\bcentenas\s+de\s+milhoes\b")),
    ("millions", re.compile(r"\b(?:varios|alguns)\s+milhoes\b")),
    ("hundreds", re.compile(r"\b(?:algumas?\s+)?centenas\s+de\b(?!\s+(?:milhoes|milhares)\b)")),
    ("thousands", re.compile(r"(?<!ou )\bmilhares\b")),
)
_MORE_THAN = re.compile(
    r"\b(?:mais (?:de|que|do que)|acima de|passa de|passar de|"
    r"ultrapassa|ultrapassar|ultrapassaram|supera|superou|more than|over|above|in excess of)\s*$"
)
_TARGET_DOUBLING = re.compile(
    r"\b(?:double|doubles|doubled|doubling|twice|dobro|dobros|dobrada|dobradas|"
    r"dobrado|dobrados|duplicar|duplicando|duplicado|duplicada)\b"
)


def _target_bound_relation(prefix: str) -> str | None:
    # A previous clause's negation does not reverse this comparison.
    # Keep commas and periods inside decimal numerals intact.
    local = re.split(r"[!?;:\n，。！？；：]|(?<!\d)[.,]|[.,](?!\d)", prefix)[-1]
    negated = bool(re.search(r"\b(?:nao|nunca|jamais|nem)\b", local))
    if _MORE_THAN.search(local):
        return "other" if negated else "more"
    if re.search(r"\bquase\s*$", local):
        return "other" if negated else "almost"
    if re.search(r"\b(?:menos (?:de|que)|ao menos|pelo menos|no minimo|no maximo|cerca de|aproximadamente)\s*$", local):
        return "other"
    return None


def _mask_spans(text: str, spans: list[tuple[int, int]]) -> str:
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


def _vague_numeric_occurrences(text: str, *, source: bool) -> list[tuple[str, int, int, str | None]]:
    found = []
    patterns = _VAGUE_SOURCE_PATTERNS if source else _VAGUE_TARGET_PATTERNS
    for kind, pattern in patterns:
        for match in pattern.finditer(text):
            if not source:
                preceding = re.findall(r"\d+(?:[.,]\d+)*|[a-z]+", text[:match.start()])
                while preceding and preceding[-1] in _WORD_CONNECTORS:
                    preceding.pop()
                if preceding and (
                    preceding[-1][0].isdigit()
                    or preceding[-1] in _WORD_VALUES
                    or preceding[-1] in _SCALE_VALUES
                ):
                    # Preserve explicit coefficients and the existing
                    # "centenas de milhares" contract.
                    continue
            suffix = re.sub(r"^\s*(?:de\s+)?", "", text[match.end():])
            unit = "ITEM" if re.match(r"(?:件|pecas?\b|porcelanas?\b)", suffix) else None
            if re.match(r"(?:[个個]?(?:稳定|穩定)?(?:就业|就業)?[岗崗]位|empregos?\b|postos?\s+de\s+trabalho\b)", suffix):
                unit = "JOB"
            if unit is None:
                unit = next((name for name, pattern in _UNIT_RULES if pattern.match(suffix)), None)
            found.append((kind, match.start(), match.end(), unit))
    # A range/category expression owns any narrower magnitude inside it:
    # "dezenas de milhares" is not an additional standalone "milhares".
    ordered = sorted(found, key=lambda item: (item[1], -(item[2] - item[1])))
    filtered: list[tuple[str, int, int, str | None]] = []
    for item in ordered:
        _kind, start, end, _unit = item
        if any(
            prior_start <= start and end <= prior_end and (start, end) != (prior_start, prior_end)
            for _prior_kind, prior_start, prior_end, _prior_unit in filtered
        ):
            continue
        filtered.append(item)
    return filtered


def _mask_vague_source(text: str) -> str:
    return _mask_spans(text, [(start, end) for _kind, start, end, _unit
                             in _vague_numeric_occurrences(text, source=True)])


def _classified_chinese_scales(text: str) -> list[tuple[Decimal, int, int, str | None]]:
    values = []
    # The colloquial 十几二十万 is a range from a little over 100,000 to
    # around 200,000. Preserve both endpoints as one bounded source phrase.
    for match in re.finditer(r"(?P<low>十[几幾])(?P<high>二十)(?P<scale>万|萬)", text):
        scale = _SCALE_VALUES[match.group("scale")]
        values.append((Decimal(10) * scale, *match.span("low"), None))
        values.append((Decimal(20) * scale, *match.span("high"), None))
    for match in _ARABIC_CHINESE_APPROX_JIN.finditer(text):
        number = _decimal_number(match.group("number"))
        if number is not None:
            values.append((number, *match.span("number"), "more"))
    # 十几万 means a value in the 100,000–199,999 range. Preserve its
    # explicit lower bound so "mais de 100 mil" passes while a smaller
    # magnitude remains a deterministic mismatch. This is deliberately
    # restricted to the colloquial 十..九十 + 几 form.
    for match in _CHINESE_TEENS_SCALED.finditer(text):
        prefix = text[max(0, match.start() - 2):match.start()]
        if prefix.endswith(("上", "近", "约", "約")):
            continue
        number = _chinese_integer(match.group("number"))
        scale = _SCALE_VALUES.get(match.group("scale"))
        if number is not None and scale is not None:
            values.append((number * scale, *match.span(), "more"))
    for match in _CHINESE_CLASSIFIED_SCALED.finditer(text):
        prefix = text[max(0, match.start() - 2):match.start()]
        if prefix.endswith(("上", "近", "约", "約")) and prefix not in {"将近", "將近"}:
            continue
        number = _chinese_integer(match.group("number"))
        if number is None:
            continue
        relation = "more" if match.group("approx") or prefix == "不止" else None
        if text[max(0, match.start() - 2):match.start()] in {"将近", "將近"}:
            relation = "almost"
        values.append((number * _SCALE_VALUES[match.group("scale")], *match.span(), relation))
    return values


def _profit_threshold_occurrences(text: str) -> list[tuple[Decimal, int, int]]:
    """An explicit profit threshold makes 千万 a financial base, not an idiom."""
    return [
        (_chinese_integer(match.group("number")), *match.span("number"))
        for match in re.finditer(
            r"利[润潤](?:超[过過]|[过過])(?P<number>千[万萬])"
            r"(?![0-9零〇一二两兩三四五六七八九十百千万萬亿億])", text,
        )
    ]


def _project_groups(text: str):
    """Keep the count of projects separate from their explicit per-project scale."""
    pattern = re.compile(
        r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億])"
        r"(?P<count>\d+|[零〇一二两兩三四五六七八九十百千]+)[个個]"
        r"(?:(?P<amount>[零〇一二两兩三四五六七八九十百千]+[亿億])"
        r"(?:美元|美金|人民币|人民幣|元)?[级級]?)?"
        r"(?:孤立)?[项項]目(?![负負][责責]人)"
    )
    found = []
    for match in pattern.finditer(text):
        raw_count = match.group("count")
        count = _decimal_number(raw_count) if raw_count.isdigit() else _chinese_integer(raw_count)
        # Keep singleton articles outside this explicit multiple-project domain.
        if count is None or count < 2:
            continue
        amount = _chinese_integer(match.group("amount")) if match.group("amount") else None
        found.append((count, *match.span("count"), amount, *match.span("amount")))
    return found


def _contextual_place_values(source: str, context_before: str) -> str:
    """Separate an increasing enumeration only after an explicit place-value list."""
    if not re.search(r"[个個][、，,\s]*十[、，,\s]*百[、，,\s]*千[、，,\s]*[万萬]\s*$", _fold(context_before)):
        return source
    numeral = r"[零〇一二两兩三四五六七八九十百千]+[万萬]"
    if re.fullmatch(rf"(?:{numeral}){{2,6}}[。.!！?？]?", source) is None:
        return source
    parts = list(re.finditer(numeral, source))
    values = [_chinese_integer(part.group()) for part in parts]
    if any(value is None for value in values) or any(left >= right for left, right in zip(values, values[1:])):
        return source
    return "，".join(part.group() for part in parts) + source[parts[-1].end():]


def _project_relation_issues(source: str, translated: str) -> list[str]:
    groups = [item for item in _project_groups(source) if item[3] is not None]
    if not groups:
        return []
    source_items = _extract_quantities(source)
    target_items = _extract_quantities(translated)
    used = set()
    for count, _count_start, _count_end, amount, amount_start, amount_end in groups:
        unit = next((item.unit for item in source_items if item.start == amount_start and item.end == amount_end), None)
        level = re.match(r"(?:美元|美金|人民币|人民幣|元)?[级級]", source[amount_end:]) is not None
        pair = None
        for count_index, target_count in enumerate(target_items):
            if count_index in used or target_count.unit != "PROJECT" or target_count.value != count:
                continue
            for amount_index, target_amount in enumerate(target_items):
                if amount_index in used or target_amount.value != amount or target_amount.unit != unit:
                    continue
                leading = re.match(r"(?:(?:de|e|a|an|and)\s+)*", translated[target_amount.start:target_amount.end])
                start = target_amount.start + leading.end()
                if start < target_count.end:
                    continue
                gap = translated[target_count.end:start]
                exact_gap = re.fullmatch(r"\s*projetos?\s*(?:(?:de|no valor de)\s+|[,;:]\s*)", gap)
                level_gap = re.fullmatch(
                    r"\s*projetos?\s+(?:(?:do nivel|do porte|da ordem|na escala)\s+de)\s+", gap,
                )
                if (level and level_gap is None) or (not level and exact_gap is None):
                    continue
                suffix = translated[target_amount.end:]
                if target_amount.unit:
                    tail = re.sub(r"^\s*(?:de\s+)?", "", suffix)
                    unit_pattern = next((pattern for name, pattern in _UNIT_RULES if name == target_amount.unit), None)
                    unit_match = unit_pattern.match(tail) if unit_pattern else None
                    if unit_match:
                        suffix = tail[unit_match.end():]
                per_project = re.match(r"\s*(?:cada\b|por\s+projeto\b)", suffix)
                terminal = re.match(r"\s*(?:$|[.!?;])", suffix)
                implicit_each = re.search(r"(?:de|no valor de)\s+$", gap) and terminal
                if per_project or implicit_each or (level and terminal):
                    pair = (count_index, amount_index)
                    break
            if pair:
                break
        if pair is None:
            return ["quantity magnitude mismatch: project count or per-project amount not preserved"]
        used.update(pair)
    return []


def _bound_occurrence_role(
    text: str, item: _Quantity, quantities: list[_Quantity], *, source: bool,
) -> str | None:
    """Identify a repeated amount only from a unique noun in its own clause."""
    clause_start, clause_end = 0, len(text)
    # A folded Portuguese copula is ':'; it is not a clause separator here.
    # Decimal commas and periods are also kept inside the same amount.
    for boundary in re.finditer(r"[!?;\n，。！？；]|(?<!\d)[.,]|[.,](?!\d)", text):
        if boundary.end() <= item.start:
            clause_start = boundary.end()
        elif boundary.start() >= item.end:
            clause_end = boundary.start()
            break
    local_quantities = [
        current for current in quantities
        if clause_start <= current.start and current.end <= clause_end
    ]
    if len(local_quantities) != 1:
        return None
    roles = (
        ("profit", r"利[润潤]", r"\b(?:lucros?|lucra|lucram|lucrar|lucrou)\b"),
        ("cost", r"成本", r"\bcustos?\b"),
    )
    found = []
    for name, chinese, portuguese in roles:
        matches = list(re.finditer(chinese if source else portuguese, text))
        # Repeated 'profit' or 'cost' subjects need a richer binding than
        # their order alone. Leave that ambiguity for the review path.
        if len(matches) == 1 and clause_start <= matches[0].start() < clause_end:
            found.append(name)
    return found[0] if len(found) == 1 else None


# User decision F7 (2026-11-22), English targets only:
# (a) the verbal measure 再...一次 ("do it once more") is preserved by
#     "again" / "once more" / "once again" / "one more time";
# (b) the ordinal 第N次/第N (N >= 2) is preserved by the English ordinal of
#     the same N ("second"/"2nd", "third"/"3rd", ...).
# Nothing else is relaxed: 一次 without 再, a different ordinal, an omitted
# number and every non-English target keep the ordinary numeric audit.
_ZH_NUMERAL_CHARS = "零〇一二两兩三四五六七八九十百千万萬亿億0-9"
_ZH_AGAIN_ONCE = re.compile(
    rf"再[^{_ZH_NUMERAL_CHARS}，。！？,.!?；;:：\s]{{0,8}}一次(?!性)"
)
_EN_AGAIN = re.compile(r"\b(?:once\s+(?:more|again)|one\s+more\s+time|again)\b")
_ZH_ORDINAL = re.compile(
    r"第(?P<number>[二两兩三四五六七八九十百][一二两兩三四五六七八九十百零〇]*|\d+)"
)
_EN_ORDINAL_WORDS = {
    "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11,
    "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
    "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
    "twentieth": 20,
}
_EN_ORDINAL = re.compile(
    r"\b(?:(?P<word>" + "|".join(_EN_ORDINAL_WORDS) + r")|(?P<digits>\d+)(?:st|nd|rd|th))\b"
)


def _pair_english_again_and_ordinals(
    source: str, translated: str,
    source_spans: list[tuple[int, int]], target_spans: list[tuple[int, int]],
) -> None:
    """Consume F7 pairs one-to-one; unmatched items stay in the numeric audit."""
    def free(match, spans):
        return not any(start < match.end() and match.start() < end for start, end in spans)

    again_source = [match for match in _ZH_AGAIN_ONCE.finditer(source) if free(match, source_spans)]
    again_target = [match for match in _EN_AGAIN.finditer(translated) if free(match, target_spans)]
    if again_source and len(again_source) == len(again_target):
        # Mask only the counted 一次; the words between 再 and 一次 stay visible.
        source_spans.extend((match.end() - 2, match.end()) for match in again_source)
        target_spans.extend(match.span() for match in again_target)

    targets = []
    for match in _EN_ORDINAL.finditer(translated):
        if not free(match, target_spans):
            continue
        value = (
            _EN_ORDINAL_WORDS[match.group("word")] if match.group("word")
            else int(match.group("digits"))
        )
        targets.append((value, match.span()))
    for match in _ZH_ORDINAL.finditer(source):
        if not free(match, source_spans):
            continue
        raw = match.group("number")
        value = int(raw) if raw.isdigit() else _chinese_integer(raw)
        if value is None or int(value) != value or value < 2:
            continue
        index = next((i for i, (target_value, _span) in enumerate(targets) if target_value == value), None)
        if index is None:
            continue
        _value, span = targets.pop(index)
        source_spans.append(match.span())
        target_spans.append(span)


def _pair_explicit_typed_quantities(source, translated, source_spans, target_spans, issues):
    """Compare explicitly equivalent clock/measure expressions without relaxing magnitudes.

    Unrecognized grammars retain the existing audit; matched expressions own
    only their exact spans. A value or unit disagreement remains blocking.
    """
    def number(value):
        if value is None:
            return None
        if re.fullmatch(r"\d+(?:[.,]\d+)?", value):
            return Decimal(value.replace(",", "."))
        if value in _WORD_VALUES:
            return Decimal(_WORD_VALUES[value])
        return _chinese_integer(value)

    def pair(kind, source_pattern, target_pattern, source_values, target_values):
        def free(text, pattern, spans):
            return [m for m in re.finditer(pattern, text)
                    if not any(a < m.end() and m.start() < b for a,b in spans)]
        left = free(source, source_pattern, source_spans)
        right = free(translated, target_pattern, target_spans)
        if not left:
            return
        if not right:
            if kind in {"time of day", "half-hour clock", "clock with seconds", "project ordinal"}:
                issues.append("quantity magnitude mismatch: explicit " + kind + " not preserved")
            return
        a = [source_values(m) for m in left]
        b = [target_values(m) for m in right]
        if len(a) != len(b) or a != b or any(v is None for v in a+b):
            issues.append("quantity magnitude mismatch: explicit " + kind + " not preserved")
            return
        source_spans.extend(m.span() for m in left)
        target_spans.extend(m.span() for m in right)

    cn = r"(?:\d{1,2}|[\u96f6\u3007\u4e00\u4e8c\u4e24\u5169\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341]{1,3})"
    def clock_parts(m):
        h, mi, sec = (number(m.group(k)) for k in ("hour","minute","second"))
        if h is None or mi is None or sec is None or not (0<=h<24 and 0<=mi<60 and 0<=sec<60):
            return None
        return (h,mi,sec)

    pair("clock with seconds",
         rf"(?P<hour>{cn})[\u70b9\u9ede](?P<minute>{cn})\u5206(?P<second>{cn})\u79d2",
         r"(?<!\w)(?P<hour>\d{1,2})\s*(?:horas?\s*,?\s*|:)(?P<minute>\d{1,2})\s*(?:minutos?\s*(?:e\s*)?|:)(?P<second>\d{1,2})(?:\s*segundos?\b|(?=$|[,.!?;])|\s+(?=(?:de\s+hoje|da\s+noite|de\s+amanha)\b))",
         clock_parts,clock_parts)

    def zh_clock(m):
        h=number(m.group("hour"))
        if h is None or not 1<=h<=12:
            return None
        afternoon=m.group("period") in ("\u4e0b\u5348","\u665a\u4e0a")
        return ((h % 12)+(12 if afternoon else 0),)
    def pt_clock(m):
        h=number(m.group("hour"))
        period=m.group("period")
        if h is None:
            return None
        if period:
            if not 1<=h<=12:
                return None
            h=(h%12)+(12 if period in ("tarde","noite","pm") else 0)
        return (h,) if 0<=h<24 else None
    pair("time of day",
         rf"(?P<period>\u4e0a\u5348|\u4e0b\u5348|\u65e9\u4e0a|\u665a\u4e0a)(?P<hour>{cn})[\u70b9\u9ede](?![\u534a\u96f6\u30070-9\u4e00\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341])",
         r"\b(?:(?:as|das|at)\s+(?P<hour>\d{1,2})(?:\s*horas?)?(?:\s+(?:da\s+)?(?P<period>manha|tarde|noite|am|pm)\b|\s*h\b)|(?!) )".replace("|(?!) ",""),
         zh_clock,pt_clock)

    def zh_half_hour_clock(m):
        hour = number(m.group("hour"))
        period = m.group("period") or ""
        if hour is None or not 0 <= hour < 24:
            return None
        if period in ("下午", "晚上", "中午"):
            if not 1 <= hour <= 12:
                return None
            hour = (hour % 12) + 12
        elif period in ("上午", "早上", "凌晨"):
            if not 1 <= hour <= 12:
                return None
            hour %= 12
        return (hour, 30)

    def target_half_hour_clock(m):
        raw_hour = next((
            m.group(name)
            for name in ("numeric_hour", "pt_hour", "en_half_hour", "en_thirty_hour")
            if m.group(name) is not None
        ), None)
        hour = number(raw_hour)
        if hour is None or not 0 <= hour < 24:
            return None
        period = (
            m.group("pt_period") or m.group("en_period")
            or m.group("en_period_word") or ""
        )
        if period:
            if not 1 <= hour <= 12:
                return None
            if period in ("tarde", "noite", "pm", "afternoon", "evening"):
                hour = (hour % 12) + 12
            else:
                hour %= 12
        return (hour, 30)

    pt_hour_words = r"(?:zero|um|uma|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|onze|doze)"
    en_hour_words = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
    half_hour_target = (
        r"(?<!\w)(?:"
        r"(?:as|at)\s+(?P<pt_hour>" + pt_hour_words + r")(?:\s+horas?)?\s+e\s+meia"
        r"|(?:at\s+)?half\s+past\s+(?P<en_half_hour>" + en_hour_words + r")"
        r"|(?:at\s+)?(?P<en_thirty_hour>" + en_hour_words + r")\s+thirty"
        r"|(?:(?:as|at)\s+)?(?P<numeric_hour>\d{1,2})\s*(?::|h)\s*30"
        r")"
        r"(?:\s+(?:da\s+)?(?P<pt_period>manha|tarde|noite)"
        r"|\s*(?P<en_period>am|pm)\b"
        r"|\s+(?:in\s+the\s+)?(?P<en_period_word>morning|afternoon|evening)\b)?"
        r"(?!\w)"
    )
    pair(
        "half-hour clock",
        rf"(?P<period>上午|下午|早上|晚上|凌晨|中午)?(?P<hour>{cn})[点點]\s*半",
        half_hour_target,
        zh_half_hour_clock,
        target_half_hour_clock,
    )

    pair("duration lower bound",
         r"(?P<n>\d+)[\u4e2a\u500b][\u591a\u4f59\u9918](?:\u5c0f\u65f6|\u5c0f\u6642)",
         r"\b(?:mais de|more than|over)\s+(?P<n>\d+)\s+(?:horas?|hours?)\b",
         lambda m:number(m.group("n")),lambda m:number(m.group("n")))

    rooms = r"(?:\d+|um|uma|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez)"
    def area_values(m):
        return tuple(number(m.group(k)) for k in ("area","rooms","living"))
    pair("area and room count",
         rf"(?P<area>\d+)[\u591a\u4f59\u9918]\u5e73(?:\u65b9\u7c73)?(?P<rooms>{cn})\u5ba4(?P<living>{cn})[\u5385\u5ef3]",
         rf"\bmais de\s+(?P<area>\d+)\s+(?:metros?\s+quadrados?|m2)\s*,?\s*(?P<rooms>{rooms})\s+quartos?\s+e\s+(?P<living>{rooms})\s+salas?\b",
         area_values,area_values)

    pair("individual distributive",
         r"\u6bcf\u4e00\u4f4d\u59d1\u5a18",
         r"\bcada\s+(?:uma\s+das\s+)?(?:mocas?|jovens)\b",
         lambda m:(1,),lambda m:(1,))

    # Explicitly typed ordinals share the same pool in both validators.
    # Bind the project/person noun instead of treating every ordinal as a
    # person; do not let a separate cardinal satisfy an ordinal.
    ordinal_words = (
        "primeir[oa]|segund[oa]|terceir[oa]|quart[oa]|quint[oa]|sext[oa]|"
        "setim[oa]|oitav[oa]|non[oa]|decim[oa]|first|second|third|fourth|"
        "fifth|sixth|seventh|eighth|ninth|tenth"
    )
    ordinal_values = {
        word: idx for idx, words in enumerate((
            ("primeiro","primeira","first"), ("segundo","segunda","second"),
            ("terceiro","terceira","third"), ("quarto","quarta","fourth"),
            ("quinto","quinta","fifth"), ("sexto","sexta","sixth"),
            ("setimo","setima","seventh"), ("oitavo","oitava","eighth"),
            ("nono","nona","ninth"), ("decimo","decima","tenth"),
        ), 1) for word in words
    }
    def typed_ordinal(m):
        value = m.group("n")
        digits = re.match(r"\d+", value)
        return Decimal(digits.group()) if digits else ordinal_values.get(value)

    for kind, zh_head, target_head in (
        ("project ordinal", r"(?:项目|項目)", r"(?:projeto|project)"),
        ("person ordinal", r"人", r"(?:pessoa|person)"),
    ):
        pair(kind,
             rf"第(?P<n>{cn})(?:[个個])?{zh_head}",
             rf"\b(?P<n>{ordinal_words}|\d+(?:st|nd|rd|th|o|a))\s+{target_head}\b",
             lambda m:number(m.group("n")),typed_ordinal)

    pair("musical pitch cent",
         r"(?P<n>\d+(?:[.,]\d+)?)(?:[\u4e2a\u500b])?\u97f3\u5206",
         r"(?<!\w)(?P<n>\d+(?:[.,]\d+)?)\s+cents?\s+(?:musicais?|de afinacao)\b",
         lambda m:number(m.group("n")),lambda m:number(m.group("n")))



_DURATION_ZH_COEFFICIENT = r"(?:\d+(?:[.,]\d+)?|[零〇一二两兩三四五六七八九十百千]+)"
_DURATION_ZH_LEFT = r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億半])"
_DURATION_PT_COEFFICIENT = (
    r"(?:\d+(?:[.,]\d+)?|um|uma|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez)"
)
_DURATION_EN_COEFFICIENT = (
    r"(?:\d+(?:[.,]\d+)?|one|two|three|four|five|six|seven|eight|nine|ten)"
)
# Specific fractional forms precede ordinary terms so "uma hora e meia"
# owns the entire expression rather than becoming an independent 1 and 0.5.
_DURATION_ZH = (
    (re.compile(rf"{_DURATION_ZH_LEFT}(?P<n>{_DURATION_ZH_COEFFICIENT})[个個]?半(?:小时|小時)"), "HOUR", True, False),
    (re.compile(rf"{_DURATION_ZH_LEFT}(?P<n>{_DURATION_ZH_COEFFICIENT})[个個]?(?:小时|小時)半"), "HOUR", True, False),
    (re.compile(rf"{_DURATION_ZH_LEFT}半[个個]?(?:小时|小時)"), "HOUR", True, True),
    (re.compile(rf"{_DURATION_ZH_LEFT}(?P<n>{_DURATION_ZH_COEFFICIENT})[个個]?(?:小时|小時)"), "HOUR", False, False),
    (re.compile(rf"{_DURATION_ZH_LEFT}(?P<n>{_DURATION_ZH_COEFFICIENT})(?:分钟|分鐘)"), "MINUTE", False, False),
)
_DURATION_PT = (
    (re.compile(rf"\b(?P<n>{_DURATION_PT_COEFFICIENT})\s+horas?\s+e\s+meia\b"), "HOUR", True, False),
    (re.compile(r"\bmeia\s+hora\b"), "HOUR", True, True),
    (re.compile(rf"\b(?P<n>{_DURATION_PT_COEFFICIENT})\s+horas?\b"), "HOUR", False, False),
    (re.compile(rf"\b(?P<n>{_DURATION_PT_COEFFICIENT})\s+minutos?\b"), "MINUTE", False, False),
)
_DURATION_EN = (
    (re.compile(rf"\b(?P<n>{_DURATION_EN_COEFFICIENT})\s+and\s+a\s+half\s+hours?\b"), "HOUR", True, False),
    (re.compile(rf"\b(?P<n>{_DURATION_EN_COEFFICIENT})\s+hours?\s+and\s+a\s+half\b"), "HOUR", True, False),
    (re.compile(r"\bhalf\s+(?:an?\s+)?hour\b"), "HOUR", True, True),
    (re.compile(rf"\b(?P<n>{_DURATION_EN_COEFFICIENT})\s+hours?\b"), "HOUR", False, False),
    (re.compile(rf"\b(?P<n>{_DURATION_EN_COEFFICIENT})\s+minutes?\b"), "MINUTE", False, False),
)


def _fractional_duration_occurrences(text: str, *, language: str):
    """Return exact typed phrases, including their literal fractional coefficient."""
    patterns = _DURATION_ZH if language == "zh" else _DURATION_PT if language == "pt" else _DURATION_EN
    found = []
    for pattern, unit, half, only_half in patterns:
        for match in pattern.finditer(text):
            if only_half:
                value = Decimal("0.5")
            else:
                coefficient = match.group("n")
                if re.fullmatch(r"\d+(?:[.,]\d+)?", coefficient):
                    value = _decimal_number(coefficient)
                elif coefficient in _WORD_VALUES:
                    value = Decimal(_WORD_VALUES[coefficient])
                else:
                    value = _chinese_integer(coefficient)
                if value is None:
                    continue
                if half:
                    value = _decimal_add_exact(value, Decimal("0.5"))
            if value < 0:
                continue
            found.append((value, unit, *match.span(), half or value != value.to_integral_value()))
    ordered = sorted(found, key=lambda item: (item[2], -(item[3] - item[2])))
    selected = []
    for item in ordered:
        if not any(prior[2] < item[3] and item[2] < prior[3] for prior in selected):
            selected.append(item)
    return selected


def _same_fractional_approximation_qualifier(source, translated, left, right) -> bool:
    """Allow exact duration conversion only when both sides retain approximation."""
    if len(left) != 1 or len(right) != 1:
        return False

    source_approx = re.compile(
        r"\u5927\u7ea6|\u5927\u7d04|\u5927\u6982|\u7ea6|\u7d04|\u5de6\u53f3"
    )
    target_approx = re.compile(
        r"\b(?:about|around|roughly|approximately|uns|cerca\s+de|por\s+volta\s+de|"
        r"em\s+torno\s+de|aproximadamente|aprox)\b"
    )

    def marker_near_duration(pattern, text, item) -> bool:
        matches = list(pattern.finditer(text))
        if len(matches) != 1:
            return False
        start, end = int(item[2]), int(item[3])
        match = matches[0]
        if match.start() > end + 24 or match.end() < max(0, start - 24):
            return False
        gap = text[match.end():start] if match.end() <= start else text[end:match.start()]
        return not re.search(
            r"\d|[零〇一二两兩三四五六七八九十点點时時:：]",
            gap,
        )

    if not marker_near_duration(source_approx, source, left[0]):
        return False
    if not marker_near_duration(target_approx, translated, right[0]):
        return False

    # Keep clock readings, time-of-day cues, seconds, and non-approximate bounds
    # fail-closed. Only a matching approximate qualifier reaches exact comparison.
    other_ambiguous = re.compile(
        r"\u8d85\u8fc7|\u8d85\u904e|\u81f3\u5c11|\u6700\u591a|\u4e0d\u5230|"
        r"\u4e0d\u8db3|\u4e0d\u6ee1|\u4e0d\u6eff|\u5c11\u4e8e|\u5c11\u65bc|"
        r"\u591a\u4e8e|\u591a\u65bc|\u5927\u4e8e|\u5927\u65bc|\u5c0f\u4e8e|"
        r"\u5c0f\u65bc|\u4e0a\u4e0b|\u4ee5\u4e0a|\u4ee5\u4e0b|\u8fd1|"
        r"\u4e0a\u5348|\u4e0b\u5348|\u65e9\u4e0a|\u665a\u4e0a|\u51cc\u6668|"
        r"\u4e2d\u5348|\u79d2|"
        r"(?<!\w)(?:\d|[\u96f6\u3007\u4e00-\u4e5d\u4e24\u5169\u5341])+"
        r"[\u70b9\u9ede\u65f6\u6642](?:\u534a|(?:\d|[\u96f6\u3007\u4e00-\u4e5d\u4e24\u5169\u5341])+\u5206?)?(?!\w)|"
        r"\b\d{1,2}\s*(?:o'clock|h(?:\s*\d{1,2})?)\b|"
        r"\b(?:almost|nearly|quase|more\s+than|less\s+than|at\s+least|at\s+most|"
        r"no\s+less\s+than|no\s+more\s+than|over|under|up\s+to|mais\s+de|"
        r"menos\s+de|pelo\s+menos|ao\s+menos|no\s+minimo|no\s+maximo|"
        r"as|at|pelas|pelos|seconds?|segundos?|milliseconds?|milissegundos?|"
        r"da\s+manha|da\s+tarde|da\s+noite|da\s+madrugada)\b|"
        r"(?<!\d)\d{1,2}[:\uff1a]\d{2}(?!\d)"
    )
    negation_near_duration = re.compile(
        r"\b(?:nao|not|never|without|nunca|jamais|sem)\b|[\u4e0d\u6ca1\u6c92\u65e0\u7121\u672a\u975e]"
    )
    for text, item in ((source, left[0]), (translated, right[0])):
        folded = _fold(text)
        start, end = int(item[2]), int(item[3])
        nearby = folded[max(0, start - 32):min(len(folded), end + 32)]
        if negation_near_duration.search(nearby):
            return False
    return not (other_ambiguous.search(source) or other_ambiguous.search(translated))

def _pair_fractional_durations(source, translated, source_spans, target_spans, issues):
    """Compare literal durations in minutes; do not normalize ambiguous clocks/bounds."""
    left = _fractional_duration_occurrences(source, language="zh")
    right = sorted(
        _fractional_duration_occurrences(translated, language="pt")
        + _fractional_duration_occurrences(translated, language="en"),
        key=lambda item: (item[2], -(item[3] - item[2])),
    )
    # The PT and EN minute/hour vocabularies are disjoint. Keep occurrences,
    # not sets of values, so one duration cannot satisfy two.
    if not any(item[4] for item in left + right):
        return
    # Exact duration equivalence is intentionally narrow. A bound, time of
    # day, seconds, or uncertain interval must not become an exact duration.
    ambiguous = (
        r"超过|超過|至少|最多|不到|不足|大约|大約|大概|约|約|左右|以上|以下|"
        r"上午|下午|早上|晚上|凌晨|中午|秒|"
        r"\b(?:as|at|pelas|pelos|about|around|almost|approximately|quase|uns|"
        r"cerca de|aproximadamente|mais de|menos de|pelo menos|ao menos|no minimo|"
        r"more than|less than|at least|at most|seconds?|segundos?|"
        r"da manha|da tarde|da noite|da madrugada)\b|"
        r"(?<!\d)\d{1,2}[:：]\d{2}(?!\d)"
    )
    def minutes(item):
        return _decimal_multiply_exact(item[0], Decimal(60) if item[1] == "HOUR" else Decimal(1))

    if re.search(ambiguous, source) or re.search(ambiguous, translated):
        if not _same_fractional_approximation_qualifier(source, translated, left, right):
            issues.append("quantity magnitude mismatch: unresolved fractional duration context")
            return
    if not left or not right or [minutes(item) for item in left] != [minutes(item) for item in right]:
        issues.append("quantity magnitude mismatch: fractional duration not preserved")
        return
    source_spans.extend((item[2], item[3]) for item in left)
    target_spans.extend((item[2], item[3]) for item in right)


def _numeric_comparison_texts(
    source: str, translated: str, *, context_before: str = "", context_after: str = "",
) -> tuple[str, str, list[str]]:
    """Keep contextual names and paired vague spans out of exact-number pools."""
    if re.search(r"[\u3400-\u9fff]", str(source or "")) is None:
        return source, translated, []
    source = _contextual_place_values(_fold(source), context_before)
    translated_hint = _fold(re.sub(r"\bé\b", ":", str(translated or ""), flags=re.IGNORECASE))
    # The YouTube subtitle for this project has the homophone 成 where the
    # quoted 六国论 line uses 城. Preserve the count as ten cities only when
    # the neighboring quote supplies 今日割五城 or the candidate itself names
    # ten cities; otherwise keep the literal numeric reading fail-closed.
    if re.fullmatch(r"明日割十成[。.!！?？]*", source):
        quote_context = _fold(f"{context_before}\n{context_after}")
        quote_is_supported = "今日割五城" in quote_context
        target_disambiguates = bool(re.search(r"\b(?:10|dez)\s+cidades?\b", translated_hint))
        if quote_is_supported or target_disambiguates:
            source = re.sub(r"十成(?=[。.!！?？]*$)", "十城", source)
    # 一两回 is a colloquial range (once or twice), not the exact value two.
    # Expand it into two explicit occurrences for deterministic comparison.
    source = re.sub(
        r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億])一两回",
        "一回两回",
        source,
    )
    # Keep the copula separate from the conjunction before folding accents.
    translated = _fold(re.sub(r"\bé\b", ":", str(translated or ""), flags=re.IGNORECASE))
    source_spans = []
    target_spans = []
    issues = []
    _pair_fractional_durations(source, translated, source_spans, target_spans, issues)
    _pair_explicit_typed_quantities(source, translated, source_spans, target_spans, issues)
    # Pair a singular month with an explicit monthly rate only when an
    # adjacent amount supplies evidence of a rate. Keep the actual amount
    # and every unrelated numeral in the deterministic comparison.
    month_rate_source = []
    for match in re.finditer(r"\u4e00[\u4e2a\u500b]\u6708", source):
        before = source[:match.start()]
        after = source[match.end():]
        amount_before = re.search(
            r"\d+(?:[.,]\d+)*(?:[\u4e07\u842c\u5343]|\u5757\u94b1|\u584a\u9322|[\u5143\u5757\u584a])$", before,
        ) or re.search(r"\d{1,3}(?:[.,]\d{3})+$", before)
        amount_after = re.match(
            r"(?:\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)*[\u4e07\u842c\u5343\u5143\u5757\u584a])",
            after,
        )
        if amount_before or amount_after:
            month_rate_source.append(match)
    month_rate_target = list(re.finditer(
        r"\b(?:por|ao|a cada)\s+(?:(?:1|um)\s+)?mes\b|\bper\s+month\b",
        translated,
    ))
    if month_rate_source and len(month_rate_source) == len(month_rate_target):
        source_spans.extend(match.span() for match in month_rate_source)
        target_spans.extend(match.span() for match in month_rate_target)

    # One-off payment must not be confused with the next occasion or an
    # installment plan. Leave ordinary disposable-object idioms unchanged.
    one_off_payment = list(re.finditer(
        r"\u4e00\u6b21\u6027(?:\u4ed8\u6e05|\u652f\u4ed8|\u4ed8\u6b3e|\u8fd8\u6e05|\u9084\u6e05)", source,
    ))
    if one_off_payment:
        payment_target = list(re.finditer(
            r"\b(?:de|em)\s+uma\s+(?:so|unica)\s+(?:vez|parcela)\b"
            r"|\bpagamento\s+(?:unico|em\s+(?:uma\s+)?parcela\s+unica)\b"
            r"|\b(?:a vista|in one payment|in a single payment|in one lump sum)\b",
            translated,
        ))
        if len(one_off_payment) != len(payment_target):
            issues.append("quantity magnitude mismatch: one-off payment not preserved")
        else:
            source_spans.extend(match.span() for match in one_off_payment)
            target_spans.extend(match.span() for match in payment_target)

    # 每一回/每次 expresses recurrence ("every time"), not a literal count
    # of one. Consume it only when the target explicitly preserves recurrence.
    recurring_source = list(re.finditer(r"每一(?:回|次)|每回|每次", source))
    recurring_target = list(re.finditer(
        r"\b(?:every|each)\s+(?:time|occasion)\b|\b(?:a cada|toda) vez\b",
        translated,
    ))
    if recurring_source and len(recurring_source) == len(recurring_target):
        source_spans.extend(match.span() for match in recurring_source)
        target_spans.extend(match.span() for match in recurring_target)
    # 这一次 means "this time" in this temporal construction, not a
    # standalone count. Consume it only when the target preserves the same
    # temporal expression; 一次 elsewhere remains subject to quantity checks.
    this_time_source = list(re.finditer(r"这一次|這一次", source))
    this_time_target = list(re.finditer(
        r"\b(?:(?:so|somente|apenas|just|only)\s+)?"
        r"(?:desta|dessa|nesta|esta)\s+vez\b|"
        r"\b(?:(?:just|only)\s+)?(?:this|that)\s+(?:one\s+)?time\b",
        translated,
    ))
    if this_time_source and len(this_time_source) == len(this_time_target):
        source_spans.extend(match.span() for match in this_time_source)
        target_spans.extend(match.span() for match in this_time_target)
    # Ordinal/deictic occurrences (第一次 "the first time", 那一次 "that
    # time", 最后一次 "the last time/chance", 上一次 "last time", 下一次
    # "next time") name an occasion, not a count of one. Consume each kind
    # only when the target has the equivalent phrase one-to-one; otherwise
    # the 1 stays in the numeric comparison. 一次性 ("one-off") and 马上
    # ("at once") are not these constructions.
    occasion_kinds = (
        ("first", r"(?:第一|头一|頭一)(?:次|回)", r"\bprimeira\s+vez\b"),
        ("this", r"(?:这|這|那)一(?:次|回)",
         r"\b(?:[dn]?esta|[dn]?essa|naquela)\s+vez\b"),
        ("last", r"(?:最后|最後)一(?:次|回)",
         r"\bultima\s+(?:vez|chance|oportunidade)\b"),
        ("previous", r"(?<![马馬])上(?:一)?(?:次|回)", r"\bultima\s+vez\b"),
        ("next", r"下一(?:次|回)", r"\bproxima\s+vez\b"),
    )
    occasion_found = {}
    for kind, source_pattern, target_pattern in occasion_kinds:
        found_source = [
            match for match in re.finditer(source_pattern + r"(?!性)", source)
            if not any(start < match.end() and match.start() < end for start, end in source_spans)
        ]
        found_target = [
            match for match in re.finditer(target_pattern, translated)
            if not any(start < match.end() and match.start() < end for start, end in target_spans)
        ]
        occasion_found[kind] = (found_source, found_target)
    # 最后一次 and 上一次 can both be rendered "ultima vez"; when both occur
    # in one line the pairing is ambiguous, so neither is consumed.
    if occasion_found["last"][0] and occasion_found["previous"][0]:
        occasion_found.pop("last")
        occasion_found.pop("previous")
    for found_source, found_target in occasion_found.values():
        if found_source and len(found_source) == len(found_target):
            source_spans.extend(match.span() for match in found_source)
            target_spans.extend(match.span() for match in found_target)

    # 一次机会 is one chance, whose Portuguese indefinite article already
    # expresses the singleton. Consume it only when the target says "uma
    # chance/oportunidade"; an omitted opportunity stays open.
    one_chance_sources = list(re.finditer(r"一次机会|一次機會", source))
    one_chance_targets = list(re.finditer(r"\b(?:um|uma)\s+(?:chance|oportunidade)\b", translated))
    if one_chance_sources and len(one_chance_sources) == len(one_chance_targets):
        source_spans.extend(match.span() for match in one_chance_sources)
        target_spans.extend(match.span() for match in one_chance_targets)

    # 一次 before a betting action means one round/turn, represented by a
    # Portuguese per-play/per-turn phrase rather than a literal count.
    one_round_sources = list(re.finditer(r"一次(?=(?:下个|下個|下注|出))", source))
    one_round_targets = list(re.finditer(r"\bpor\s+(?:jogada|rodada|vez)\b", translated))
    if one_round_sources and len(one_round_sources) == len(one_round_targets):
        source_spans.extend(match.span() for match in one_round_sources)
        target_spans.extend(match.span() for match in one_round_targets)

    # One jin per price unit is represented by "por jin" in Portuguese.
    # This narrow pairing requires a price marker immediately before 一斤 and
    # a target currency; a plain one-jin weight remains in the numeric audit.
    jin_rate_sources = [
        match for match in re.finditer(r"一斤", source)
        if re.search(r"(?:块钱|塊錢|元钱|元錢|块|塊|元)\s*$", source[:match.start()])
    ]
    jin_rate_targets = list(re.finditer(r"\bpor\s+jin\b", translated))
    if (jin_rate_sources and len(jin_rate_sources) == len(jin_rate_targets)
            and re.search(r"\b(?:yuans?|renminbi|rmb)\b", translated)):
        source_spans.extend(match.span() for match in jin_rate_sources)
        target_spans.extend(match.span() for match in jin_rate_targets)
    _pair_english_again_and_ordinals(source, translated, source_spans, target_spans)
    source_vague = _vague_numeric_occurrences(source, source=True)
    target_vague = _vague_numeric_occurrences(translated, source=False)
    unused = list(target_vague)
    for kind, start, end, unit in source_vague:
        explicit_more = source[max(0, start - 2):start] == "不止"
        more = explicit_more or kind == "over_ten_million"
        match_index = next((
            index for index, (target_kind, target_start, _target_end, target_unit) in enumerate(unused)
            if (kind == target_kind or (kind == "over_thousand" and target_kind == "thousands"))
            and unit == target_unit
            and (
                target_kind not in {"over_ten_million", "over_thousand"}
                or not re.search(r"\b(?:nao|nunca|jamais|nem|sem)\b",
                    re.split(r"[,;.!?]", translated[:target_start])[-1])
            )
            and (
                "more" if target_kind == "over_ten_million"
                else ("more" if explicit_more else None) if target_kind == "over_thousand"
                else _target_bound_relation(translated[max(0, target_start - 40):target_start])
            ) == ("more" if more else None)
        ), None)
        source_spans.append((start, end))
        if match_index is None:
            issues.append("quantity magnitude mismatch: vague source quantity not preserved")
        else:
            _kind, target_start, target_end, _unit = unused.pop(match_index)
            target_spans.append((target_start, target_end))
            if explicit_more:
                # Only this proven comparative use of 不止 is consumed.
                # Any separate grammatical negative remains in the source.
                source_spans.append((start - 2, start))
    # A remaining "mais de 1000" is an explicit threshold, not an
    # unsupported vague class. Keep its number for the ordinary occurrence
    # audit and compare its relation against the explicit source below.
    literal_threshold_targets = [item for item in unused if item[0] in {"over_thousand", "over_ten_million"}]
    unused = [item for item in unused if item[0] not in {"over_thousand", "over_ten_million"}]
    if unused:
        issues.append("quantity magnitude mismatch: unsupported vague target quantity")
        target_spans.extend((start, end) for _kind, start, end, _unit in unused)

    # The observed alias must have both canonical source spelling and an
    # agentive construction. Only its embedded 2 is consumed; any separate
    # quantity (for example, 2只狗) remains available to the numeric audit.
    canonical_context = source + " " + _fold(context_before) + " " + _fold(context_after)
    if re.search(r"[让讓](?:他)?杜二狗(?=拿|把)", canonical_context):
        aliases = list(re.finditer(r"(?<=[让讓])(?:他)?杜2狗(?=把|拿)", source))
        source_names = len(re.findall(r"杜(?:二|2)狗", source))
        target_names = len(re.findall(r"\bdu\s+ergou\b", translated))
        if aliases and target_names == source_names:
            for alias in aliases:
                digit = source.index("2", alias.start(), alias.end())
                source_spans.append((digit, digit + 1))

    bindings = list(re.finditer(r"\bwanli\b", translated))
    consumed_bindings = set()
    for match in re.finditer(r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億])[万萬]里", source):
        before, after = source[:match.start()], source[match.end():]
        if before.endswith("沉"):
            # The observed ASR surname 沉 remains unresolved until source
            # recovery establishes the spelling; a target cannot establish it.
            continue
        shen_name = before.endswith("沈")
        name_prefix = before[:-1] if shen_name else before
        # A verified initial vocative/subject (or its explicit name list)
        # supplies a positive boundary. A suffix 你 alone is not enough:
        # 相隔万里你... still contains a literal distance.
        nominal_boundary = re.fullmatch(
            r"\s*(?:(?:沈)?[万萬]里先生(?:和|与|與|、))*", name_prefix,
        ) is not None
        nominal = nominal_boundary and bool(re.match(r"(?:先生|你|大老[远遠]从)", after))
        if shen_name:
            # Human apposition or the observed 连...甚至...都 enumeration
            # supplies additional source evidence; bare 沈万里 remains unresolved.
            nominal = nominal or bool(re.match(r"(?:那个老家伙|那個老家伙|那個老傢伙)", after))
            nominal = nominal or (
                name_prefix.strip() in {"连", "連"}
                and re.search(r"甚至.+都", after) is not None
            )
        standalone = source.strip(" \t\r\n,，。.!！?？") == match.group()
        if standalone:
            nominal = bool(re.match(
                r"\s*你也?[别別](?:太)?(?:[着著]急|[担擔]心)",
                _fold(context_after),
            )) and bool(str(context_before or "").strip())
        if not nominal:
            continue
        binding = next((
            index for index, item in enumerate(bindings)
            if index not in consumed_bindings
            and (not shen_name or re.search(r"\bshen\s+$", translated[:item.start()]))
        ), None)
        if binding is not None:
            consumed_bindings.add(binding)
            source_spans.append(match.span())

    # Explicit classifier amounts retain their base and their observed relation.
    # Do not accept an exact 200 million for 两个多亿, or exact 100 for 将近一个亿.
    source_quantities = _extract_quantities(source)
    bounded = [
        (value, start, end, relation, next((
            item.unit for item in source_quantities
            if item.value == value and item.start == start and item.end == end
        ), None))
        for value, start, end, relation in _classified_chinese_scales(source)
    ]
    profit_spans = {(start, end) for _value, start, end in _profit_threshold_occurrences(source)}
    for item in source_quantities:
        if any(start <= item.start and item.end <= end for _value, start, end, _relation, _unit in bounded):
            continue
        prefix = source[:item.start]
        approximate_more = source[item.start:item.end].endswith(("多", "余", "餘")) and not any(
            value == item.value and start == item.start and relation == "more"
            for value, start, _end, relation, _unit in bounded
        )
        more = (
            item.value >= 1000
            and (
                approximate_more
                or re.search(r"(?:不止|超[过過])$", prefix) is not None
                or (item.start, item.end) in profit_spans
            )
            and not re.search(r"(?:不是|并非|並非|未必|不一定|没有|沒有|没|沒|未)$", prefix[:-2])
        )
        if more:
            bounded.append((item.value, item.start, item.end, "more", item.unit))
        elif any(
            item.value == (1000 if target_kind == "over_thousand" else 10000000)
            for target_kind, _start, _end, _unit in literal_threshold_targets
        ):
            # A literal equal amount cannot silently acquire a lower bound.
            bounded.append((item.value, item.start, item.end, None, item.unit))
    if bounded:
        # Include exact companions with the same value/unit. Their lack of
        # a bound must not lend an occurrence to another clause's comparator.
        seed_bounds = list(bounded)
        for item in source_quantities:
            if any(start == item.start and end == item.end for _value, start, end, _relation, _unit in bounded):
                continue
            if any(
                value == item.value and (unit is None or item.unit is None or unit == item.unit)
                for value, _start, _end, _relation, unit in seed_bounds
            ):
                bounded.append((item.value, item.start, item.end, None, item.unit))
        bounded.sort(key=lambda item: (item[1], item[2]))
        target_quantities = _extract_quantities(_mask_spans(translated, target_spans))
        used = set()
        def target_relation(item, relation):
            leading = re.match(r"(?:(?:de|e|a|an|and)\s+)*", translated[item.start:item.end])
            start = item.start + leading.end()
            prefix = translated[max(0, start - 40):start]
            return _target_bound_relation(prefix) == relation
        for value, _start, _end, relation, unit in bounded:
            same_value = [
                (index, item) for index, item in enumerate(target_quantities)
                if index not in used and item.value == value
            ]
            if not same_value:
                # The ordinary multiset audit already diagnoses an omitted
                # or changed magnitude. There is no relation left to compare.
                continue
            compatible = [
                (index, item) for index, item in same_value
                if unit is None or item.unit is None or item.unit == unit
            ]
            peer_relations = {
                other_relation for other_value, _other_start, _other_end, other_relation, other_unit in bounded
                if other_value == value and (unit is None or other_unit is None or unit == other_unit)
            }
            if len(peer_relations) > 1:
                source_item = next((
                    item for item in source_quantities if item.start == _start and item.end == _end
                ), None)
                role = _bound_occurrence_role(source, source_item, source_quantities, source=True) if source_item else None
                compatible = [
                    (index, item) for index, item in compatible
                    if role is not None and _bound_occurrence_role(
                        translated, item, target_quantities, source=False,
                    ) == role
                ]
                # Equal values cannot be aligned by relation or position
                # alone. A repeated/unknown noun stays unresolved.
                if len(compatible) != 1:
                    compatible = []
            index = next((index for index, item in compatible if target_relation(item, relation)), None)
            if index is None:
                issues.append("quantity magnitude mismatch: explicit approximate relation not preserved")
            else:
                used.add(index)
                if relation == "more" and source[max(0, _start - 2):_start] == "不止":
                    source_spans.append((_start - 2, _start))
    source = _mask_spans(source, source_spans)
    translated = _mask_spans(translated, target_spans)
    issues.extend(_project_relation_issues(source, translated))
    # 10h is an hour only when the Chinese source explicitly supplies a
    # time-of-day context; do not broaden digit-in-word matching generally.
    if re.search(r"(?:上午|下午|早上|晚上|凌晨|中午)\s*(?:[01]?\d|2[0-3])点", source):
        translated = re.sub(r"\b([01]?\d|2[0-3])h\b", r"\1 h", translated)
    return source, translated, list(dict.fromkeys(issues))


_COLLOQUIAL_YUAN_RE = re.compile(
    r"(?<![\d.,])(?P<whole>\d+)[\u5757\u584a](?P<tenth>[0-9])"
    r"(?=$|[\s,\uff0c.\u3002!\uff01?\uff1f;\uff1b:\u7684\u94b1\u9322])"
)

def _colloquial_yuan_amounts(text):
    return [(Decimal(m.group("whole")) + Decimal(m.group("tenth")) / 10,
             m.start(), m.end()) for m in _COLLOQUIAL_YUAN_RE.finditer(text)]


def _extract_quantities(text: str) -> list[_Quantity]:
    folded = _mask_vague_source(_mask_indefinite_pt_counts(_fold(text)))
    # In these adjective/verb collocations 十分 means "very", not ten points.
    # Keep the exception lexical and offset-preserving; explicit 十分之一 and
    # numeric/score constructions continue through the ordinary quantity path.
    folded = re.sub(
        r"十分(?=(?:干净|乾淨|荣幸|榮幸|努力|漂亮|充裕|满意|滿意|精致|精緻|暴躁|具有|感激))",
        "＊＊",
        folded,
    )
    # Visual perception after yi-yan is idiomatic "at a glance", not a count.
    # Mask only the leading one and preserve offsets for all later quantities.
    folded = re.sub(
        r"\u4e00(?=\u773c(?=(?:\u5c31)?(?:\u80fd|\u53ef(?:\u4ee5)?|\u4fbf)?(?:\u770b(?:\u5230|\u89c1|\u898b|\u51fa|\u6e05|\u7a7f|\u61c2)|\u53ef\u89c1)))",
        "\uff0a",
        folded,
    )
    # These are lexical/idiomatic uses, not explicit counts: disposable 一次性,
    # "at a glance" 乍一眼, place deixis 这一块, the fixed 排一块 phrase, and
    # the classifier phrase 扯下来一块 (a piece). Preserve all offsets.
    folded = re.sub(r"一次性", lambda match: "＊" * len(match.group()), folded)
    folded = re.sub(r"(?<=乍)一(?=眼)", "＊", folded)
    for idiom in (r"这一块", r"排一块(?:儿)?", r"下来一块(?:儿)?"):
        folded = re.sub(idiom, lambda match: "＊" * len(match.group()), folded)
    # 这么一回事 means "this sort of thing"; 一 is a determiner, not a count.
    folded = re.sub(r"这么一回事", lambda match: "＊" * len(match.group()), folded)
    folded = re.sub(
        r"(?:两三|兩三|二三|一两|一兩)块(?=[\u3400-\u9fff])",
        lambda match: "＊" * len(match.group()),
        folded,
    )
    # 搭在一块 means that two things go together; 块 is not a yuan marker.
    # Mask only this fixed idiom and preserve offsets for all other quantities.
    folded = re.sub(r"搭在一块(?:儿)?", lambda match: "＊" * len(match.group()), folded)
    # 二次元 is the lexicalized "2D/anime world" term. Its 元 is not the
    # yuan currency unit; mask the whole token while preserving source offsets.
    folded = re.sub(r"(?:二|2)次元", lambda match: "＊" * len(match.group()), folded)
    # 日理万机 is an idiom meaning to handle many affairs each day; 万 is
    # rhetorical here, not a literal count of 10,000. Keep the string length
    # stable because quantity spans below are indexed into this normalized text.
    folded = re.sub(r"日理[万萬](?=[机機])", "日理＊", folded)
    folded = re.sub(r"(?<![0-9零〇一二两兩三四五六七八九十百千万萬亿億])[万萬]年[历曆歷](?!史)", "＊＊＊", folded)
    # In a result comparison, 翻一倍 / 重一倍 mean a doubling (factor 2),
    # not a literal factor of one. Keep spans stable for the later parsers.
    folded = re.sub(r"(翻|重)一倍", r"\1二倍", folded)
    raw: list[tuple[Decimal, int, int, Decimal | None]] = []
    colloquial_prices = _colloquial_yuan_amounts(folded)
    colloquial_price_spans = {(start, end) for _value, start, end in colloquial_prices}
    raw.extend((value, start, end, None) for value, start, end in colloquial_prices)
    # 一两个小时 expresses the bounded endpoints one or two hours. Preserve
    # both explicit values and mask only their numeral glyphs so later parsers
    # do not count the same phrase again.
    range_matches = list(re.finditer(r"(?P<one>一|1)(?P<two>两|兩|二|2)个(?P<unit>小时|小時)", folded))
    if range_matches:
        chars = list(folded)
        for match in range_matches:
            raw.append((Decimal(1), *match.span("one"), None))
            raw.append((Decimal(2), *match.span("two"), None))
            for group in ("one", "two"):
                start, end = match.span(group)
                chars[start:end] = "＊" * (end - start)
        folded = "".join(chars)
    # Carry both endpoints when Portuguese renders an explicit short range
    # followed by hours ("1 ou 2 horas"). The lower endpoint has no local
    # unit suffix, so capture it here instead of losing it to the unit parser.
    for match in re.finditer(
        r"(?P<low>\d+(?:[.,]\d+)?)[\s]*(?:ou|or)[\s]*(?P<high>\d+(?:[.,]\d+)?)[\s]+(?P<unit>horas?|hours?)\b",
        folded,
    ):
        low, high = _decimal_number(match.group("low")), _decimal_number(match.group("high"))
        if low is not None and high is not None:
            raw.append((low, *match.span("low"), None))
            raw.append((high, *match.span("high"), None))
    # Arabic digits before Chinese 点 are intentionally untyped: depending on
    # context the word may mean clock time or a game score, while the explicit
    # numeral itself must still survive translation.
    for match in re.finditer(r"(?P<number>\d+)(?=点|點)", folded):
        if any(start < match.end("number") and match.start("number") < end for _value, start, end, _scale in raw):
            continue
        raw.append((Decimal(match.group("number")), *match.span("number"), None))
    # Unqualified 翻倍 / 重倍 means a factor of two, matching target-side
    # "double" and "dobro". Preserve the source span for later relation checks.
    for match in re.finditer(r"(?:翻|重)(?:了)?倍", folded):
        raw.append((Decimal(2), *match.span(), None))
    approximate_age_spans: set[tuple[int, int]] = set()
    optional_person_spans: set[tuple[int, int]] = set()
    ordinal_spans: set[tuple[int, int]] = set()
    pair_person_spans: set[tuple[int, int]] = set()
    project_spans: set[tuple[int, int]] = set()
    project_people_spans: set[tuple[int, int]] = set()
    for match in re.finditer(
        r"第(?P<number>\d+(?:[.,]\d+)*|[零〇一二两兩三四五六七八九十百千]+)",
        folded,
    ):
        number_text = match.group("number")
        number = (
            _decimal_number(number_text)
            if re.fullmatch(r"\d+(?:[.,]\d+)*", number_text)
            else _chinese_integer(number_text)
        )
        if number is None:
            continue
        span = match.span("number")
        ordinal_spans.add(span)
        if not any(start == span[0] and end == span[1] for _value, start, end, _scale in raw):
            raw.append((number, *span, None))
    for value, start, end in _profit_threshold_occurrences(folded):
        raw.append((value, start, end, None))
    for count, start, end, amount, amount_start, amount_end in _project_groups(folded):
        raw.append((count, start, end, None))
        project_spans.add((start, end))
        if amount is not None:
            raw.append((amount, amount_start, amount_end, None))
    for match in re.finditer(r"(?<![0-9.,])(?P<number>\d+)(?=\s+projetos?\b)", folded):
        number = Decimal(match.group("number"))
        if number >= 2:
            raw.append((number, *match.span("number"), None))
            project_spans.add(match.span("number"))
    for match in re.finditer(
        r"第(?P<number>[一二两兩三四五六七八九十]+)[个個]"
        r"(?=[让讓][^第，。！？；:\n]{1,60}?的人(?:$|[，。！？；:\n]|和|与|與))",
        folded,
    ):
        value = _chinese_integer(match.group("number"))
        span = match.span("number")
        ordinal_spans.add(span)
        if not any(start == span[0] and end == span[1] for _value, start, end, _scale in raw):
            raw.append((value, *span, None))
    for value, start, end, _relation in _classified_chinese_scales(folded):
        raw.append((value, start, end, None))
    # Chinese omits the coefficient one in exact magnitude labels such as
    # 百万 (one million) and 千万 (ten million). These are explicit values,
    # unlike vague forms such as 千万级, which were masked above.
    for match in _CHINESE_COMPOUND_SCALED.finditer(folded):
        if (
            match.group("coefficient") == "千"
            and match.group("scale") in {"万", "萬"}
            and re.match(r"(?:别|別|不要|不能|不可|不可以|勿|莫要|小心)", folded[match.end():])
        ):
            # 千万别/千万不要 are emphatic idioms, not ten million units.
            continue
        if any(start < match.end() and match.start() < end for _value, start, end, _scale in raw):
            continue
        coefficient = Decimal(100 if match.group("coefficient") == "百" else 1_000)
        scale = _SCALE_VALUES.get(match.group("scale"))
        if scale is not None:
            raw.append((_decimal_multiply_exact(coefficient, scale), *match.span(), scale))
    short_scale_matches = list(_ARABIC_CHINESE_SHORT_SCALE.finditer(folded))
    approximate_scaled_matches = list(_CHINESE_APPROX_SCALED.finditer(folded))
    counted_matches = [
        counted for counted in _ARABIC_CHINESE_COUNTED.finditer(folded)
        if not any(
            counted.start() < scaled.end() and scaled.start() < counted.end()
            for scaled in short_scale_matches
        )
    ]

    # Chinese conversational amounts commonly abbreviate the thousands after
    # 万: 1万2 = 12,000 and 10万2 = 102,000. Do this before the ordinary
    # number+scale pass so the shorter 1万/10万 match is not double-counted.
    for match in short_scale_matches:
        number = _decimal_number(match.group("number"))
        scale = _SCALE_VALUES.get(match.group("scale"))
        tail_text = match.group("tail")
        tail = Decimal(tail_text) if tail_text.isdecimal() else Decimal(_CHINESE_DIGITS[tail_text])
        if number is not None and scale is not None:
            raw.append((_decimal_add_exact(
                _decimal_multiply_exact(number, scale),
                _decimal_shift(_decimal_multiply_exact(tail, scale), -1),
            ), match.start(), match.end(), scale))

    # Plain Arabic counts in Chinese use a classifier or a count noun rather
    # than a scale word: 1000人, 1000个亲兵, 1000羽林军. Keep this separate
    # from scaled numbers so 1000万 is still read once as ten million.
    for match in counted_matches:
        number = _decimal_number(match.group("number"))
        if number is not None:
            raw.append((number, match.start(), match.start("number") + len(match.group("number")), None))

    # Explicit Arabic counts before the object classifier 颗 are exact for
    # plural quantities. Ignore singleton classifier use, which is often
    # rendered idiomatically as an article in Portuguese.
    for match in _ARABIC_CHINESE_OBJECT_COUNTED.finditer(folded):
        if any(start < match.end() and match.start() < end for _value, start, end, _scale in raw):
            continue
        number = _decimal_number(match.group("number"))
        if number is not None and number >= 2:
            raw.append((number, *match.span("number"), None))

    # Chinese classifiers and kinship nouns can mark a people count even when
    # it is written with Chinese numerals (一个人, 两名 guard, 几十号人).
    # Approximate 几十 is represented as ten so it matches Portuguese "dezenas".
    for match in _CHINESE_PERSON_COUNTED.finditer(folded):
        numeral = match.group("number")
        if numeral in {"几十", "幾十"}:
            number = Decimal(10)
        else:
            number = _chinese_integer(numeral)
        if number is not None:
            raw.append((number, match.start(), match.start("number") + len(numeral), None))

    for match in _CHINESE_HYBRID_PERSON_COUNTED.finditer(folded):
        number = _decimal_number(match.group("number"))
        if number is not None:
            raw.append((number, match.start(), match.end("number"), None))

    for match in _CHINESE_GROUP_COUNTED.finditer(folded):
        number_start = match.start("number")
        if any(
            item_start <= number_start < item_end
            for _value, item_start, item_end, _scale in raw
        ):
            continue
        numeral = match.group("number")
        number = _chinese_integer(numeral)
        if number is not None:
            raw.append((number, match.start("number"), match.end("number"), None))

    for match in _CHINESE_PAIR_PRONOUN.finditer(folded):
        raw.append((Decimal(2), match.start(), match.end(), None))

    for match in _ARABIC_CLASSIFIED_SCALED.finditer(folded):
        if any(start < match.end() and match.start() < end for _value, start, end, _scale in raw):
            continue
        number = _decimal_number(match.group("number"))
        scale = _SCALE_VALUES.get(match.group("scale"))
        if number is not None and scale is not None:
            raw.append((_decimal_multiply_exact(number, scale), match.start(), match.end(), scale))

    for match in _ARABIC_SCALED.finditer(folded):
        if any(short.start() == match.start() and match.end() <= short.end() for short in short_scale_matches):
            continue
        number = _decimal_number(match.group("number"))
        scale = _SCALE_VALUES.get(match.group("scale"))
        if number is not None and scale is not None:
            raw.append((_decimal_multiply_exact(number, scale), match.start(), match.end(), scale))

    # Explicit Arabic values followed by Chinese "more than / and a bit"
    # (for example, 1,000多积分) are quantities even without a classifier or
    # scale suffix. Scaled forms are already owned by _ARABIC_SCALED above.
    for match in _ARABIC_CHINESE_APPROX_UNSCALED.finditer(folded):
        if any(start < match.end() and match.start() < end for _value, start, end, _scale in raw):
            continue
        number = _decimal_number(match.group("number"))
        if number is not None:
            raw.append((number, *match.span(), None))
            # Immediate age units own this value before any later person noun.
            if re.match(r"[岁歲]", folded[match.end():]):
                approximate_age_spans.add(match.span())

    # 三百多万/三百余萬 preserve the same explicit base magnitude as
    # "mais de tres milhoes"; the approximation marker must not hide the
    # number from the deterministic quantity guard.
    for match in approximate_scaled_matches:
        if match.group("approx") in {"几", "幾"}:
            # 十几万 is already read once by _classified_chinese_scales; do
            # not count the same span twice. Keep its exclusion of 上/近/约
            # (approximate bounds) for the wider N几万 form as well.
            if any(start == match.start() and end == match.end() for _value, start, end, _scale in raw):
                continue
            if folded[max(0, match.start() - 2):match.start()].endswith(("上", "近", "约", "約")):
                continue
        number = _chinese_integer(match.group("number"))
        scale = _SCALE_VALUES.get(match.group("scale"))
        if number is not None and scale is not None:
            raw.append((_decimal_multiply_exact(number, scale), match.start(), match.end(), scale))

    for match in _CHINESE_RUN.finditer(folded):
        # A counted numeral such as 一千名 is also a scaled run.
        # Suppress the same occupied span, never equal values elsewhere.
        if any(start <= match.start() and match.end() <= end for _value, start, end, _scale in raw):
            continue
        if any(
            approximate.start() < match.end() and match.start() < approximate.end()
            for approximate in approximate_scaled_matches
        ):
            continue
        if match.group() in {"千万", "千萬"} and re.match(
            r"(?:别|不要|不能|不可|不可以|勿|莫要|小心)", folded[match.end():]
        ):
            # 千万别/千万不要 are emphatic idioms, not ten million units.
            continue
        value = _chinese_scaled_value(match.group())
        preceded_by_digit = match.start() > 0 and (
            folded[match.start() - 1].isdigit()
            or folded[match.start() - 1] in "多余餘几幾约約近来來上下左右"
        )
        if value is None and not preceded_by_digit and match.group() in {"千", "万", "萬"} and re.match(
            r"(?:亩|畝|斤|元|块|塊|人|名|兵|户|戶|件|头|頭|里|年|月|天|次|个|個)",
            folded[match.end():],
        ):
            # Bare scales before a Chinese counter are explicit quantities:
            # 万亩 (10,000 mu), 千兵 (1,000 soldiers), etc.
            value = _SCALE_VALUES.get(match.group())
        if value is not None:
            raw.append((value, match.start(), match.end(), None))

    tokens = list(_WORD_TOKEN.finditer(folded))
    for unit_match in re.finditer(r"\bprojetos?\b", folded):
        owned = [
            (start, end) for _value, start, end, _scale in raw
            if end <= unit_match.start() and re.fullmatch(r"\s*", folded[end:unit_match.start()])
        ]
        if owned:
            project_spans.update(owned)
            continue
        preceding = [token for token in tokens if token.end() <= unit_match.start()]
        selected, start = [], unit_match.start()
        for token in reversed(preceding):
            word = token.group()
            if word == "dos":
                # Portuguese projetos fixes the language: dos is de+os,
                # including "um dos projetos" and "dos dois projetos".
                if selected:
                    break
                continue
            if word not in _WORD_VALUES and word not in _WORD_CONNECTORS:
                break
            selected.insert(0, word)
            start = token.start()
        number = _word_number(selected)
        if number is not None and number >= 2:
            raw.append((number, start, unit_match.start(), None))
            project_spans.add((start, unit_match.start()))
    # An ordinal person is not a count of people. Reuse the established
    # Portuguese ordinal recognizers, but require the explicit noun pessoa.
    from novelfinder.services.translation_review_signals import _PT_WRITTEN_ORDINALS
    for number, pattern in _PT_WRITTEN_ORDINALS.items():
        for match in pattern.finditer(folded):
            if re.match(r"\s+pessoa\b", folded[match.end():]):
                raw.append((Decimal(number), *match.span(), None))
                ordinal_spans.add(match.span())
    for match in re.finditer(r"(?<!\w)([1-9]|10)[oa](?=\s+pessoa\b)", folded):
        raw.append((Decimal(match.group(1)), *match.span(), None))
        ordinal_spans.add(match.span())
    for match in re.finditer(
        r"\b(?:os\s+dois|as\s+duas)(?=\s*$|[^\w\s]|\s+(?:vieram|chegaram|foram|ficaram|tentaram|estavam|apostaram|apostam|apostando|sao|estao|tem|t[eê]m)\b)",
        folded,
    ):
        raw.append((Decimal(2), *match.span(), None))
        pair_person_spans.add(match.span())
    for index, token_match in enumerate(tokens):
        scale = _SCALE_VALUES.get(token_match.group())
        if scale is None:
            continue
        if index + 1 < len(tokens):
            following = tokens[index + 1]
            following_scale = _SCALE_VALUES.get(following.group())
            gap = folded[token_match.end():following.start()]
            if (following_scale is not None and following_scale > scale
                    and re.fullmatch(r"\s*(?:(?:and|e)\s*)?", gap)):
                # "six hundred thousand" is one 600,000 quantity, not both
                # 600 and 600,000.
                continue
        if any(
            start <= token_match.start() and token_match.end() <= end
            for _value, start, end, _item_scale in raw
        ):
            continue
        selected: list[str] = []
        start = token_match.start()
        cursor = index - 1
        while cursor >= 0 and len(selected) < 8:
            word = tokens[cursor].group()
            if word not in _WORD_VALUES and word != "hundred" and word not in _WORD_HALVES and word not in _WORD_CONNECTORS:
                break
            gap_to_scale = folded[tokens[cursor].end():token_match.start()]
            if word == "dos" and re.search(r"\d", gap_to_scale):
                # Portuguese "dos mil mu" is "of the thousand mu", while
                # Spanish "dos mil" means two thousand. An intervening digit
                # shows that dos belongs to the preceding Portuguese phrase.
                break
            selected.insert(0, word)
            start = tokens[cursor].start()
            cursor -= 1
        number = _word_number(selected)
        if (
            number is None
            and all(token in _WORD_CONNECTORS for token in selected)
            and not re.search(r"\d+(?:[.,]\d+)?\s*$", folded[:token_match.start()])
        ):
            # A bare scale word (mil/thousand) means one thousand; numeric
            # forms such as "10 mil" are already handled by _ARABIC_SCALED.
            number = Decimal(1)
        if number is not None:
            end = token_match.end()
            tail = index + 1
            while tail < len(tokens) and tokens[tail].group() in _WORD_CONNECTORS and tail - index <= 2:
                tail += 1
            if tail < len(tokens) and tokens[tail].group() in _WORD_HALVES and tail - index <= 3:
                number = _decimal_add_exact(number, Decimal("0.5"))
                end = tokens[tail].end()
            elif tail < len(tokens) and tail == index + 2:
                # Portuguese/English compound cardinals can continue after a
                # scale: "três mil e oitocentos" is 3,800, not 3,000. Read
                # only an explicitly joined, smaller cardinal and leave any
                # following scale to its own pass ("três milhões e
                # oitocentos mil" must not become 3,000,800).
                connector = tokens[index + 1].group()
                if connector in _WORD_CONNECTORS and re.fullmatch(
                    r"\s+", folded[token_match.end():tokens[index + 1].start()],
                ):
                    remainder_tokens: list[str] = []
                    remainder_end = tokens[index + 1].end()
                    cursor = index + 2
                    previous_end = tokens[index + 1].end()
                    while cursor < len(tokens) and len(remainder_tokens) < 7:
                        word = tokens[cursor].group()
                        if word in _SCALE_VALUES or (
                            word not in _WORD_VALUES
                            and word != "hundred"
                            and word not in _WORD_CONNECTORS
                            and word not in _WORD_HALVES
                        ):
                            break
                        if not re.fullmatch(r"\s+", folded[previous_end:tokens[cursor].start()]):
                            break
                        remainder_tokens.append(word)
                        remainder_end = tokens[cursor].end()
                        previous_end = remainder_end
                        cursor += 1
                    remainder = _word_number(remainder_tokens)
                    # A joined smaller cardinal completes the number ("tres
                    # mil e oitocentos" = 3,800; "tres mil e cinquenta" =
                    # 3,050, so an added remainder is still compared). Only
                    # an occurrence count stays separate: "tres mil e duas
                    # vezes" is 3,000 and 2.
                    if (
                        remainder is not None
                        and Decimal(0) < remainder < scale
                        and not (
                            cursor < len(tokens)
                            and (
                                tokens[cursor].group() in _SCALE_VALUES
                                or tokens[cursor].group() in {"vez", "vezes", "time", "times"}
                            )
                        )
                    ):
                        number = _decimal_add_exact(number, remainder / scale)
                        end = remainder_end
            raw.append((_decimal_multiply_exact(number, scale), start, end, scale))

    # Whole-number people counts are the only unscaled count nouns compared
    # across Chinese and Portuguese/English here. This covers forms such as
    # 1000人 / 1000 people without interpreting dates or duration numerals.
    for match in _ARABIC_PERSON_COUNTED.finditer(folded):
        number = _decimal_number(match.group("number"))
        if number is not None:
            number_end = match.start("number") + len(match.group("number"))
            raw.append((number, match.start(), number_end, None))
            if re.match(_PROJECT_LEADER_PT, folded[match.start("counter"):]):
                project_people_spans.add((match.start(), number_end))

    for unit_match in _WORD_PERSON_UNIT.finditer(folded):
        cursor = len(tokens) - 1
        while cursor >= 0 and tokens[cursor].start() >= unit_match.start():
            cursor -= 1
        selected: list[str] = []
        start = unit_match.start()
        scan = cursor
        while scan >= 0 and len(selected) < 8:
            word = tokens[scan].group()
            if word not in _WORD_VALUES and word != "hundred" and word not in _WORD_CONNECTORS and word not in _WORD_HALVES:
                break
            selected.insert(0, word)
            start = tokens[scan].start()
            scan -= 1
        # In Portuguese "dos dois agentes", dos is a contraction, not
        # the Spanish numeral two. Keep the real numeral in the phrase.
        project_leader = re.match(_PROJECT_LEADER_PT, folded[unit_match.start():]) is not None
        if project_leader or unit_match.group() in {"homens", "pessoas", "guardas", "soldados", "agentes", "criminosos", "funcionarios"}:
            selected = [word for word in selected if word != "dos"]
        number = _word_number(selected)
        if number is None:
            continue
        if any(item_start >= start and item_end <= unit_match.start() for _value, item_start, item_end, _scale in raw):
            continue
        raw.append((number, start, unit_match.start(), None))
        if project_leader:
            project_people_spans.add((start, unit_match.start()))
        numeral_words = [word for word in selected if word not in _WORD_CONNECTORS]
        explicit_one = re.search(r"\b(?:apenas|so|somente|exatamente|unicamente)\s*$", folded[:start])
        if number == 1 and numeral_words in (["um"], ["uma"]) and not explicit_one:
            optional_person_spans.add((start, unit_match.start()))

    # Plain numeric measures such as "30.000 jin" and unscaled Chinese
    # measures such as "一亩" are explicit quantities too. Add only complete
    # number+unit pairs and avoid duplicating a quantity already parsed as a
    # scale phrase.
    for match in _CHINESE_MEASURED.finditer(folded):
        if any(start < match.end() and match.start() < end for _value, start, end, _scale in raw):
            continue
        numeral = match.group("number")
        number = _chinese_integer(numeral)
        if number is None:
            continue
        if match.group("unit") in {"块", "塊"}:
            # Preserve the existing financial classifier's together idiom.
            if numeral == "一" and folded[:match.start()].endswith("走在"):
                continue
            # Larger explicit amounts already belong to the scaled producer.
            # Do not turn a vague 千八百/上千 or a suffix of 几百 into money.
            previous = folded[match.start() - 1] if match.start() else ""
            if number >= 1000 or (previous and (
                previous in "0123456789零〇一二两兩三四五六七八九十百千万萬亿億兆几幾数數点點"
                or (previous in "上近约約" and numeral[0] in "十百千")
            )):
                continue
            # A terminal price, a price modifier, or terminal 一本 marks
            # money. Spaces, dimensions and a conjunction before an object
            # do not: 一百块 石头 / 三百块一米长的木板 / 一百块和三百块石头.
            after = folded[match.end():].lstrip()
            if re.match(
                r"(?:$|[^\w\s]|[钱錢的]|一本(?=$|[^\w\s]))", after,
            ) is None:
                continue
        raw.append((number, match.start("number"), match.end("number"), None))

    for match in _ARABIC_MEASURED.finditer(folded):
        number_start, number_end = match.span("number")
        if any(start < match.end() and match.start() < end for _value, start, end, _scale in raw):
            continue
        number = _decimal_number(match.group("number"))
        if number is not None:
            raw.append((number, number_start, number_end, None))

    # Keep Brazilian/European thousands punctuation when a grouped numeral
    # has no following unit (for example, Chinese 三千八 -> "3.800"). The
    # existing decimal parser already normalizes this format to 3800.
    for match in re.finditer(r"(?:(?<![\w.,])|(?<=[\u3400-\u9fff]))(?P<number>\d{1,3}(?:[.,]\d{3})+)(?:(?![\w.,])|(?=[\u3400-\u9fff]))", folded):
        if any(start < match.end("number") and match.start("number") < end for _value, start, end, _scale in raw):
            continue
        number = _decimal_number(match.group("number"))
        if number is not None:
            raw.append((number, *match.span("number"), None))

    for unit_match in _WORD_MEASURED_UNIT.finditer(folded):
        cursor = len(tokens) - 1
        while cursor >= 0 and tokens[cursor].start() >= unit_match.start():
            cursor -= 1
        selected: list[str] = []
        start = unit_match.start()
        scan = cursor
        is_month_unit = unit_match.group() in {"month", "months", "mes", "meses"}
        while scan >= 0 and len(selected) < 8:
            word = tokens[scan].group()
            if not selected and word in {"new", "different", "other"}:
                scan -= 1
                continue
            if not selected and is_month_unit and word in {
                "first", "last", "primeira", "primeiras", "primeiro", "primeiros",
                "primera", "primeras", "primero", "primeros", "ultima", "ultimas",
                "ultimo", "ultimos",
            }:
                scan -= 1
                continue
            if word not in _WORD_VALUES and word not in _WORD_HALVES and word not in _WORD_CONNECTORS:
                break
            selected.insert(0, word)
            start = tokens[scan].start()
            scan -= 1
        number = _word_number(selected)
        if number is None:
            continue
        if any(
            item_start >= start and item_end <= unit_match.start()
            and re.fullmatch(r"[\s,.;:!?-]*", folded[item_end:unit_match.start()])
            for _value, item_start, item_end, _scale in raw
        ):
            continue
        # The backward scan stops at a scale word, so for "tres mil e
        # oitocentos yuan" it sees only "e oitocentos". That remainder is
        # already part of the parsed 3,800; do not add it again as 800.
        if any(
            item_start < unit_match.start() and start < item_end
            and re.fullmatch(r"[\s,.;:!?-]*", folded[item_end:unit_match.start()])
            for _value, item_start, item_end, _scale in raw
        ):
            continue
        raw.append((number, start, unit_match.start(), None))

    # English "once" is an occurrence count. It is handled separately from
    # _WORD_VALUES because Spanish "once" means eleven and must stay 11.
    for match in re.finditer(r"\bonce\b", folded):
        if any(start < match.end() and match.start() < end for _value, start, end, _scale in raw):
            continue
        raw.append((Decimal(1), *match.span(), None))

    # Ordinal time expressions encode a single occurrence without an overt
    # numeral: "primeira/ultima vez", "first/last time".
    for match in re.finditer(
        r"\b(?:primeir[oa]|primer[oa]|ultim[oa]|first|last)\s+(?:vez|time)\b",
        folded,
    ):
        if any(start < match.end() and match.start() < end for _value, start, end, _scale in raw):
            continue
        raw.append((Decimal(1), *match.span(), None))

    for match in _TARGET_DOUBLING.finditer(folded):
        if any(start < match.end() and match.start() < end for _value, start, end, _scale in raw):
            continue
        raw.append((Decimal(2), *match.span(), None))

    for match in _WORD_PERSON_PRONOUN_COUNTED.finditer(folded):
        # "você um bônus" / "nos um pouco" does not count a person.
        # If um/uma qualifies a recognized human noun, that producer
        # already owns its optional span (for example, "um agente").
        if match.group("number") in {"um", "uma"}:
            continue
        number_start, number_end = match.span("number")
        # A numeral already attached to a measure is not a new person:
        # "para você uma mu" owns the uma span as land area.
        if any(start < number_end and number_start < end for _value, start, end, _scale in raw):
            continue
        number = _word_number([match.group("number")])
        if number is not None:
            raw.append((number, number_start, number_end, None))

    # A coordinated range such as "one or two times" represents two allowed
    # source counts, not their arithmetic sum. Replace quantities parsed by the
    # ordinary unit recognizer with the two explicit endpoints.
    for match in re.finditer(
        r"\b(?P<one>one|um|uma)\s+(?:or|ou)\s+"
        r"(?P<two>two|dois|duas)\s+"
        r"(?P<unit>times?|vezes|kinds?|types?|varieties?|tipos?|variedades?|meals?|seasons?)\b",
        folded,
    ):
        raw = [
            item for item in raw
            if not (match.start() <= item[1] and item[2] <= match.end())
        ]
        raw.append((Decimal(1), *match.span("one"), None))
        raw.append((Decimal(2), *match.span("two"), None))

    # Multiple specialized producers may identify the same ordinal numeral.
    # Deduplicate only identical spans/value/scale; repeated numbers elsewhere
    # stay distinct and remain part of the multiset audit.
    raw = list(dict.fromkeys(raw))
    raw.sort(key=lambda item: (item[1], item[2], item[0]))
    # Combine contiguous descending scales such as "one million five hundred
    # thousand" into one amount. Separate scales with a unit or sentence break
    # remain separate quantities.
    combined: list[tuple[Decimal, int, int, Decimal | None]] = []
    for item in raw:
        if combined:
            previous = combined[-1]
            gap = folded[previous[2]:item[1]]
            descending_scale = (
                previous[3] is not None and item[3] is not None and item[3] < previous[3]
            )
            contiguous_phrase = len(gap) <= 8 and re.fullmatch(
                r"[\s,]*(?:(?:and|e|y)[\s,]*)?", gap
            ) is not None
            if descending_scale and contiguous_phrase:
                combined[-1] = (_decimal_add_exact(previous[0], item[0]), previous[1], item[2], previous[3])
                continue
        combined.append(item)
    raw = combined

    quantities: list[_Quantity] = []
    for index, (value, start, end, _scale) in enumerate(raw):
        next_start = raw[index + 1][1] if index + 1 < len(raw) else len(folded)
        before = folded[max(0, start - 14):start]
        after = folded[end:min(next_start, end + 24)]
        # A unit immediately following the number belongs to that quantity.
        # Only inspect the prefix when no local suffix identifies the unit;
        # concatenating both sides can borrow the prior segment's unit.
        suffix_units = [
            (match.start(), order, name)
            for order, (name, pattern) in enumerate(_UNIT_RULES)
            if (match := pattern.search(after)) is not None
        ]
        unit = min(suffix_units)[2] if suffix_units else None
        if unit is None:
            unit = next((name for name, pattern in _UNIT_RULES if pattern.search(before)), None)
        if (start, end) in colloquial_price_spans:
            unit = "CNY"
        elif (start, end) in approximate_age_spans:
            unit = "AGE_YEAR_MORE"
        elif (start, end) in ordinal_spans or (unit == "PERSON" and folded[:start].endswith("第")):
            unit = "PERSON_ORDINAL"
        elif (start, end) in pair_person_spans:
            unit = "PERSON"
        elif (start, end) in project_spans:
            unit = "PROJECT"
        elif (start, end) in project_people_spans:
            unit = "PERSON"
        quantities.append(_Quantity(
            value=_decimal_normalize_exact(value), unit=unit, start=start, end=end,
            optional_reference=unit == "PERSON" and (start, end) in optional_person_spans,
        ))
    # Bound pair pronouns enumerate two known people: "dois agentes,
    # um ficou ... e o outro tentou ...". A following finite predicate keeps
    # an article in "um carro" from creating a person, and a same-sentence
    # antecedent is required. Missing references remain missing quantities.
    predicate = r"(?:ficou|fica|ficava|tentou|tenta|tentava|apostou|apostaram|apostam|protegeu|protege|protegia|perseguiu|persegue|perseguia|cuidou|cuida|guardou|guarda|foi|era|estava|sao|estao|tem|t[eê]m)"
    pair_pattern = re.compile(
        rf"\b(?P<first>um)(?=\s+{predicate}\b)[^.!?\n]*?"
        rf"\bo\s+(?P<second>outro)(?=\s+{predicate}\b)"
    )
    references: list[_Quantity] = []
    for match in pair_pattern.finditer(folded):
        antecedents = [
            item for item in quantities
            if item.unit == "PERSON" and item.value == 2 and item.end <= match.start()
            and not re.search(r"[.!?\n]", folded[item.end:match.start()])
        ]
        if not antecedents:
            continue
        for name in ("first", "second"):
            start, end = match.span(name)
            if not any(item.start <= start < item.end for item in quantities):
                references.append(_Quantity(Decimal(1), "PERSON", start, end, optional_reference=True))
    return sorted([*quantities, *references], key=lambda item: (item.start, item.end))


def _format_values(values: list[_Quantity]) -> str:
    ordered = sorted((item.value for item in values))
    return ",".join(format(value, "f").rstrip("0").rstrip(".") if "." in format(value, "f") else format(value, "f") for value in ordered)


def _literal_duration_minutes(text: str, item: _Quantity) -> Decimal | None:
    """Prove an adjacent HOUR/MINUTE duration without interpreting clock time."""
    if item.unit not in {"HOUR", "MINUTE"} or item.optional_reference:
        return None
    folded = _fold(text)
    numeral = folded[item.start:item.end].strip()
    if re.fullmatch(r"\d+(?:[.,]\d+)*", numeral):
        parsed = _decimal_number(numeral)
    elif re.fullmatch(r"[零〇一二两兩三四五六七八九十百千半]+", numeral):
        parsed = _chinese_integer(numeral)
    elif re.fullmatch(r"[a-z]+(?:[\s-]+[a-z]+)*", numeral):
        words = re.findall(r"[a-z]+", numeral)
        # Shared Spanish/Portuguese 'dos' is not an unambiguous duration coefficient.
        parsed = None if "dos" in words else _word_number(words)
    else:
        return None
    if parsed is None or parsed != item.value or parsed < 0:
        return None
    unit_match = re.match(
        r"\s*(?:个|個)?(?P<unit>小时|小時|horas?|hours?|分钟|分鐘|minutos?|minutes?)(?![a-z])",
        folded[item.end:],
    )
    if unit_match is None:
        return None
    unit_text = unit_match.group("unit")
    explicit_unit = "HOUR" if unit_text in {"小时", "小時", "hora", "horas", "hour", "hours"} else "MINUTE"
    if explicit_unit != item.unit:
        return None
    before = folded[:item.start]
    after = folded[item.end + unit_match.end():]
    # Refuse suffixes of compound/fractional numerals and signed partial matches.
    # Examples: 'um e meio' must be one complete coefficient; 'um ... meia'
    # split around a unit and '一个半小时' need their own exact parser.
    if re.search(r"(?:[0-9零〇一二两兩三四五六七八九十百千半][个個]?|[-−/])\s*$", before):
        return None
    if re.match(r"\s*(?:半|(?:e|and)\s+(?:meio|meia|half)\b)", after):
        return None
    # A clock reading is not a duration. Keep the original gate for these
    # contexts, including 'às duas horas', 'duas horas da tarde' and 14:30.
    clause_before = re.split(r"[.!?;，。！？；\n]", before)[-1]
    clause_after = re.split(r"[.!?;，。！？；\n]", after)[0]
    local_clause = clause_before + numeral + " " + unit_text + clause_after
    if re.search(r"(?<!\d)(?:[01]?\d|2[0-3])[:：][0-5]\d(?!\d)", local_clause):
        return None
    if re.search(r"(?:\b(?:as|at|pelas|pelos)|上午|下午|早上|晚上|凌晨|中午)\s*$", before):
        return None
    if re.match(r"\s+(?:da|de)\s+(?:manha|tarde|noite|madrugada)\b", after):
        return None
    # Do not establish equivalence for an approximate/bounded duration here;
    # its relation must remain with the existing context/semantic audit.
    if re.search(
        r"(?:超过|超過|至少|最多|不到|大约|大約|大概|约|約|近|少于|少於|多于|多於|"
        r"\b(?:about|around|over|under|more than|less than|at least|at most|"
        r"cerca de|aproximadamente|mais de|menos de|pelo menos|no minimo|no maximo|quase))\s*$",
        before,
    ):
        return None
    return _decimal_multiply_exact(parsed, Decimal(60) if item.unit == "HOUR" else Decimal(1))



def _compound_duration_scope_is_explicit(text: str, items: list[_Quantity]) -> bool:
    """Require complete numeric coverage before removing compound quantities.

    The legacy extractor intentionally ignores some units and lexical numerals.
    A new arithmetic equivalence must not make an ignored extra quantity vanish
    (for example, the seconds in 1 hour 30 minutes 15 seconds). Refusing this
    optional normalization leaves the ordinary validation/review path intact.
    """
    folded = _fold(text)
    # Inspect the whole utterance, including suffixes and abbreviated markers.
    # A conservative refusal is preferable to claiming exactness for a bound.
    if re.search(
        r"超过|超過|至少|至多|最多|不到|不足|不满|不滿|大约|大約|大概|约|約|近|"
        r"少于|少於|多于|多於|大于|大於|小于|小於|左右|上下|以上|以下|多|余|餘|几|幾|"
        r"\b(?:about|around|over|under|almost|nearly|roughly|approximately|circa|within|some|"
        r"more than|less than|fewer than|at least|at most|up to|or more|or less|or so|"
        r"cerca de|por volta de|em torno de|aproximadamente|aprox|mais de|menos de|"
        r"pelo menos|no minimo|no maximo|ou mais|ou menos|quase|ate|uns|umas)\b",
        folded,
    ):
        return False
    # Bare/indefinite smaller time units can carry a quantity even when the
    # coefficient is an article or an unsupported written numeral.
    if re.search(r"秒|\b(?:seconds?|segundos?|milliseconds?|milissegundos?|secs?|msecs?)\b", folded):
        return False
    spans = [(item.start, item.end) for item in items if not item.optional_reference]
    def covered(start: int, end: int) -> bool:
        return any(left <= start and end <= right for left, right in spans)
    # Unicode numeric characters include Arabic and formal Chinese numerals;
    # half is added explicitly because it has no Unicode numeric property.
    if any((character.isnumeric() or character == "半") and not covered(index, index + 1)
           for index, character in enumerate(folded)):
        return False
    number_words = set(_WORD_VALUES) | set(_WORD_HALVES) | set(_SCALE_VALUES)
    for token in re.finditer(r"[a-z]+", folded):
        if token.group() in number_words and not covered(*token.span()):
            return False
    return True


def _explicit_duration_groups(
    text: str, items: list[_Quantity],
) -> list[tuple[Decimal, set[int], bool]] | None:
    """Group only adjacent, literal integral HOUR + sub-hour MINUTE terms."""
    if not _compound_duration_scope_is_explicit(text, items):
        return None
    folded = _fold(text)
    ordered = sorted(enumerate(items), key=lambda pair: (pair[1].start, pair[1].end))
    consumed: set[int] = set()
    groups: list[tuple[Decimal, set[int], bool]] = []
    for position, (index, item) in enumerate(ordered):
        if index in consumed or item.unit not in {"HOUR", "MINUTE"}:
            continue
        value = _literal_duration_minutes(text, item)
        if value is None:
            return None
        members = {index}
        compound = False
        if item.unit == "HOUR" and item.value == item.value.to_integral_value() and position + 1 < len(ordered):
            next_index, minute = ordered[position + 1]
            suffix = re.match(
                r"\s*(?:\u4e2a|\u500b)?(?P<unit>\u5c0f\u65f6|\u5c0f\u6642|horas?|hours?)(?![a-z])",
                folded[item.end:],
            )
            if suffix is not None:
                hour_end = item.end + suffix.end()
                gap = folded[hour_end:minute.start]
                chinese = suffix.group("unit") in {"\u5c0f\u65f6", "\u5c0f\u6642"}
                adjacent = minute.start >= hour_end and bool(re.fullmatch(
                    r"\s*" if chinese else r"\s+(?:e|and)\s+", gap,
                ))
                if (adjacent and next_index not in consumed and not minute.optional_reference
                        and minute.unit in {"MINUTE", "POINT"} and Decimal(0) <= minute.value < Decimal(60)
                        and minute.value == minute.value.to_integral_value()):
                    minute_text = text
                    proven_item = minute
                    minute_suffix = re.match(
                        r"\s*(?P<unit>\u5206\u949f|\u5206\u9418|\u5206(?!\u94b1|\u9322|\u6570|\u6578)|minutos?|minutes?)(?![a-z])",
                        folded[minute.end:],
                    )
                    if minute_suffix is not None:
                        unit_end = minute.end + minute_suffix.end()
                        bare_chinese_minute = minute_suffix.group("unit") == "\u5206"
                        if minute.unit == "POINT" and chinese and bare_chinese_minute:
                            # Reclassify a bare Chinese minute only inside this contiguous compound.
                            # The inserted glyph follows both numeric spans, so their offsets stay valid.
                            minute_text = folded[:unit_end] + "\u949f" + folded[unit_end:]
                            proven_item = _Quantity(minute.value, "MINUTE", minute.start, minute.end)
                        elif minute.unit != "MINUTE":
                            minute_text = ""
                        minute_value = _literal_duration_minutes(minute_text, proven_item) if minute_text else None
                        if minute_value is not None:
                            value = _decimal_add_exact(value, minute_value)
                            members.add(next_index)
                            compound = True
        groups.append((value, members, compound))
        consumed.update(members)
    return groups


def _paired_compound_duration_remainders(
    source: str, translated: str, source_items: list[_Quantity], translated_items: list[_Quantity],
) -> tuple[list[_Quantity], list[_Quantity]]:
    """Discharge exact ordered duration groups, preserving every other quantity."""
    left = _explicit_duration_groups(source, source_items)
    right = _explicit_duration_groups(translated, translated_items)
    if not left or not right or len(left) != len(right):
        return source_items, translated_items
    if not any(compound for _value, _members, compound in [*left, *right]):
        return source_items, translated_items
    if any(a[0] != b[0] for a, b in zip(left, right)):
        return source_items, translated_items
    left_members = set().union(*(members for _value, members, _compound in left))
    right_members = set().union(*(members for _value, members, _compound in right))
    return (
        [item for index, item in enumerate(source_items) if index not in left_members],
        [item for index, item in enumerate(translated_items) if index not in right_members],
    )


def _paired_exact_duration_remainders(
    source: str, translated: str, source_items: list[_Quantity], translated_items: list[_Quantity],
) -> tuple[list[_Quantity], list[_Quantity]]:
    """Discharge only a complete, ordered, one-to-one exact duration pairing."""
    source_durations = [(index, item) for index, item in enumerate(source_items) if item.unit in {"HOUR", "MINUTE"}]
    target_durations = [(index, item) for index, item in enumerate(translated_items) if item.unit in {"HOUR", "MINUTE"}]
    if not source_durations or len(source_durations) != len(target_durations):
        return source_items, translated_items
    source_durations.sort(key=lambda pair: (pair[1].start, pair[1].end))
    target_durations.sort(key=lambda pair: (pair[1].start, pair[1].end))
    if not any(left.unit != right.unit for (_, left), (_, right) in zip(source_durations, target_durations)):
        return source_items, translated_items
    for (_, left), (_, right) in zip(source_durations, target_durations):
        left_minutes = _literal_duration_minutes(source, left)
        right_minutes = _literal_duration_minutes(translated, right)
        if left_minutes is None or right_minutes is None or left_minutes != right_minutes:
            return source_items, translated_items
    source_paired = {index for index, _item in source_durations}
    target_paired = {index for index, _item in target_durations}
    return (
        [item for index, item in enumerate(source_items) if index not in source_paired],
        [item for index, item in enumerate(translated_items) if index not in target_paired],
    )


def _paired_arabic_approx_age_remainders(
    source: str, translated: str, source_items: list[_Quantity], translated_items: list[_Quantity],
) -> tuple[list[_Quantity], list[_Quantity]]:
    """Discharge only explicit N-more-years-old / mais de N anos pairs."""
    ages = [item for item in source_items if item.unit == "AGE_YEAR_MORE"]
    if not ages:
        return source_items, translated_items
    source_folded, target_folded = _fold(source), _fold(translated)
    targets = list(re.finditer(
        r"\bmais\s+de\s+(?P<number>\d+(?:[.,]\d+)*)(?=\s+anos?\b)", target_folded,
    ))
    if len(ages) != len(targets):
        return source_items, translated_items
    for age, target in zip(ages, targets):
        if _decimal_number(target.group("number")) != age.value:
            return source_items, translated_items
        # Extra negation or bounds cannot be erased by the local age phrase.
        if re.search(r"(?:nao|nem|nunca|jamais)(?:\s+(?:tem|tinha|tenha|tiver|teria|possui|possuia))?\s*$",
                     target_folded[max(0, target.start() - 24):target.start()]):
            return source_items, translated_items
        if re.search(r"(?:不满|不滿|未满|未滿|不到|不足|至多|最多|至少|不超过|不超過|约|約|近)$",
                     source_folded[max(0, age.start - 6):age.start]):
            return source_items, translated_items
        if re.match(r"[岁歲](?:以[上下]|左右|上下)", source_folded[age.end:]):
            return source_items, translated_items
    age_spans = {(item.start, item.end) for item in ages}
    target_spans = {match.span("number") for match in targets}
    return (
        [item for item in source_items if (item.start, item.end) not in age_spans],
        [item for item in translated_items if (item.start, item.end) not in target_spans],
    )


def quantity_fidelity_issues(
    source: str, translated: str, *, context_before: str = "", context_after: str = "",
) -> list[str]:
    """Reject changed explicit magnitudes and explicitly named unit substitutions."""
    source, translated, context_issues = _numeric_comparison_texts(
        source, translated, context_before=context_before, context_after=context_after,
    )
    from novelfinder.services.translation_chinese_written_numbers import _percentage_occurrences
    source_percentages = _percentage_occurrences(source, source=True)
    if source_percentages:
        target_percentages = _percentage_occurrences(translated, source=False)
        source_values = sorted(value for value, _start, _end in source_percentages)
        target_values = sorted(value for value, _start, _end in target_percentages)
        if source_values != target_values:
            return [
                *context_issues,
                "quantity magnitude mismatch: "
                f"percentage source={source_values}; translated={target_values}",
            ]
        source = _mask_spans(source, [(start, end) for _value, start, end in source_percentages])
        translated = _mask_spans(
            translated,
            [(start, end) for _value, start, end in target_percentages],
        )
    source_all = _extract_quantities(source)
    translated_all = _extract_quantities(translated)
    source_items = [item for item in source_all if not item.optional_reference]
    translated_items = [item for item in translated_all if not item.optional_reference]
    # A Chinese 第N ordinal must remain ordinal in Portuguese/English. Match
    # only ordinal target forms and only when the source actually has 第N, so
    # common words such as "segundo" are never treated as quantities globally.
    source_ordinals = [item for item in source_items if item.unit == "PERSON_ORDINAL"]
    if source_ordinals:
        from novelfinder.services.translation_review_signals import (
            _EN_WRITTEN_ORDINALS, _PT_WRITTEN_ORDINALS,
        )
        target_folded = _fold(translated)
        ordinal_matches: list[_Quantity] = []
        for match in re.finditer(r"(?<!\w)(?P<number>\d+)(?:st|nd|rd|th|o|a)(?!\w)", target_folded):
            ordinal_matches.append(_Quantity(Decimal(match.group("number")), "PERSON_ORDINAL", *match.span()))
        for patterns in (_EN_WRITTEN_ORDINALS,):
            for number, pattern in patterns.items():
                for match in pattern.finditer(target_folded):
                    ordinal_matches.append(_Quantity(Decimal(number), "PERSON_ORDINAL", *match.span()))
        translated_items.extend(
            item for item in ordinal_matches
            if not any(
                existing.value == item.value
                and existing.start <= item.end
                and item.start <= existing.end
                for existing in translated_items
            )
        )
    # In Chinese, 一眼 is one glance. The Portuguese article in "um olhar" /
    # "uma olhada" expresses that count, but the general target parser masks
    # these as indefinite articles. Restore only the count paired with this
    # exact source measure; unrelated numerals remain subject to normal checks.
    source_folded = _fold(source)
    one_glance_spans = {
        (match.start(), match.start() + 1)
        for match in re.finditer(r"一(?=眼)", source_folded)
    }
    source_glance_ones = sum(
        item.value == 1 and (item.start, item.end) in one_glance_spans
        for item in source_items
    )
    if source_glance_ones:
        translated_folded = _fold(translated)
        for match in re.finditer(r"\b(?:um|uma)\s+(?:olhar|olhada)\b", translated_folded):
            if source_glance_ones <= 0:
                break
            if any(item.start < match.end() and match.start() < item.end for item in translated_items):
                continue
            translated_items.append(
                _Quantity(Decimal(1), None, match.start(), match.end())
            )
            source_glance_ones -= 1
    # 犹豫半眼 is a colloquial expression for hesitating briefly, not a
    # measurable half-eye quantity. Permit only a natural moment/second
    # rendering when this exact idiom appears with 犹豫; keep all other
    # numeric and unit comparisons unchanged.
    half_glance_spans = {
        (match.start("half"), match.end("half"))
        for match in re.finditer(r"犹豫(?P<half>半)眼", source_folded)
    }
    if half_glance_spans:
        translated_folded = _fold(translated)
        brief_hesitation = re.search(
            r"\bhesit\w*\b[^.!?\n]{0,35}\b(?:por\s+)?(?:um|uma)\s+"
            r"(?:breve\s+)?(?:instante|momento|segundo)\b|"
            r"\bhesit\w*\b[^.!?\n]{0,35}\b(?:for\s+)?(?:a|one)\s+"
            r"(?:brief\s+)?(?:moment|second)\b",
            translated_folded,
        )
        if brief_hesitation:
            source_items = [
                item for item in source_items
                if not (
                    item.value == Decimal("0.5")
                    and (item.start, item.end) in half_glance_spans
                )
            ]
    # An article or a bound pronoun may render an explicit singleton,
    # but does not invent an extra person when the source names a bare
    # noun or distributes an already counted group with 分别.
    for current, other, all_items in (
        (source_items, translated_items, source_all),
        (translated_items, source_items, translated_all),
    ):
        explicit_count = sum(item.unit == "PERSON" and item.value == 1 for item in current)
        required_count = sum(item.unit == "PERSON" and item.value == 1 for item in other)
        needed = max(0, required_count - explicit_count)
        current.extend([item for item in all_items if item.optional_reference][:needed])
    # A Chinese singleton classifier often means "alone/by oneself" and is
    # naturally rendered without an explicit numeral in Portuguese/English.
    # Keep the blocker when the target does give a people count; permit an
    # idiomatic singleton omission when it does not.
    target_has_person_count = any(item.unit == "PERSON" for item in translated_items)
    source_items = [
        item for item in source_items
        if not (item.unit == "PERSON" and item.value == 1 and not target_has_person_count)
    ]
    if not source_items and not translated_items:
        return context_issues

    source_items, translated_items = _paired_compound_duration_remainders(
        source, translated, source_items, translated_items,
    )
    source_items, translated_items = _paired_exact_duration_remainders(
        source, translated, source_items, translated_items,
    )
    source_items, translated_items = _paired_arabic_approx_age_remainders(
        source, translated, source_items, translated_items,
    )
    source_values = sorted(item.value for item in source_items)
    translated_values = sorted(item.value for item in translated_items)
    if source_values != translated_values:
        return [*context_issues,
            "quantity magnitude mismatch: "
            f"source={_format_values(source_items)}; translated={_format_values(translated_items)}"
        ]

    source_by_value: dict[Decimal, list[str | None]] = {}
    translated_by_value: dict[Decimal, list[str | None]] = {}
    for item in source_items:
        source_by_value.setdefault(item.value, []).append(item.unit)
    for item in translated_items:
        translated_by_value.setdefault(item.value, []).append(item.unit)
    for value in sorted(source_by_value):
        source_units = sorted(source_by_value[value], key=lambda unit: unit or "")
        translated_units = sorted(translated_by_value.get(value, []), key=lambda unit: unit or "")
        if source_units != translated_units and any(source_units) and any(translated_units):
            return [*context_issues,
                f"quantity unit mismatch: magnitude={format(value, 'f')}; "
                f"source={','.join(unit or 'unspecified' for unit in source_units)}; "
                f"translated={','.join(unit or 'unspecified' for unit in translated_units)}"
            ]
    return context_issues
