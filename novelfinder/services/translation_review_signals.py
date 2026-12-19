"""Warnings for automatic translation decisions; this module never mutates text."""
from __future__ import annotations
import re
from typing import Any

from novelfinder.services.subtitle_quality import (
    _EN_NUMBER_WORDS, _PT_NUMBER_WORDS, _ascii_fold,
    _parse_target_number_words, financial_fidelity_issues,
)
from novelfinder.services.translation_semantic_constraints import semantic_fidelity_issues

_NUM = re.compile(r"(?<![0-9A-Za-z])\d+(?:[.,]\d+)*(?![0-9A-Za-z])")
_HYBRID_WAN = re.compile(
    r"(?<!\d)(?P<base>\d+(?:[.,]\d+)?)\s*[万萬]\s*(?P<tail>\d)(?!\d)"
)
_ARABIC_CLASSIFIED_SCALE = re.compile(
    r"(?P<number>\d+(?:[.,]\d+)*)(?:个|個)(?P<scale>万亿|萬億|亿|億|万|萬)"
)
_SOURCE_NEG = re.compile(r"不|没|無|无|别(?!人)|未|不能|不会|不要|[并並]非")
# Lexicalized Mandarin expressions containing a negative character are not
# necessarily grammatical negations requiring literal negative markers.
# This also removes common A-not-A polar questions (行不行, 能不能): they ask
# whether an action is possible and do not require a negative word in Portuguese.
_LEXICALIZED_NEG = re.compile(
    r"无耻|無恥|不错|不錯|不好意思|对不起|對不起|不过|不過|"
    r"行不行|好不好|是不是|对不对|對不對|能不能|可以不可以|"
    r"会不会|會不會|有没有|有沒有|要不要|愿不愿意|願不願意|"
    r"万一|萬一|不如|不一[样樣]|恨不得|动不动|動不動|差不多|"
    r"果不其然|好久不见|好久不見|"
    r"天不亮|说不定|說不定|大不了|不然|算不算|累不累|"
    r"瞧见没|瞧見沒|听见没|聽見沒|听见没有|聽見沒有|"
    r"发现没有|發現沒有|回来没有|回來沒有|还来不及|還來不及|"
    r"好不容易|一声不吭|一聲不吭|没影了|沒影了|没用|沒用|"
    r"无聊|無聊|得不行|不就完了|不就行了|不就知道了|"
    r"不成功便成仁|不懂事|大逆不道|赔不是|賠不是|"
    r"有什么不一样|有什麼不一樣|"
    r"大不一样|大不一樣|哪儿不一样|哪兒不一樣|跟别的?不一样|"
    r"跟別的?不一樣|别人|別人|还不是|了没有|還沒敗|还没败|"
    r"魂不守舍|魂不守求|"
    # Keep the reassurance separate from 事先 (beforehand) / 事故 (accident).
    r"(?:没事|沒事)(?!\s*先)(?=$|[\s，。！？；：、,.!?;:吧吗嗎呢啊呀啦了的])|"
    r"深藏不露|"
    # Mask only the lexical token, leaving any later grammatical negative intact.
    # Guard verb complements / nouns where the same glyphs still negate a fact.
    r"未[来來](?!得及|[过過到])|分[别別]|知不知道|"
    r"(?:没错|沒錯)(?=$|[\s，。！？；：、,.!?;:这這那我你他她它咱您])|"
    r"不管(?=是[^。！？.!?\r\n]*(?:还是|還是))|"
    # 不管花多少钱 means "no matter how much it costs"; 不管 is concessive,
    # not a negative that needs a literal Portuguese marker.
    r"不管(?=花[^。！？.!?\r\n]*?(?:钱|錢))|"
    r"(?:无论|無論)(?![据據证證]|文(?:证明|證明|支持))|"
    r"[级級][别別]|[别別]墅|[别別]的|"
    # Lexical items and polar questions: the negative character is not a
    # missing Portuguese "não" (the translator may express the meaning with
    # an adjective, an idiom, or a simple yes/no question).
    r"认不认识|敢不敢|肯不肯|够不够|蠢不蠢|怕不怕|舍不舍得|"
    # 没准 (= "maybe") only; 没准备 / 没准时 / 没准确 / 没准许 still negate.
    r"要不|不舒服|行动不便|不便|不小心|万劫不复|[没沒]准(?![备備时時确確许許])|"
    r"迫不及待|无辜|無辜|无障碍|無障礙|不少|"
    # In 区别, 别 is part of the noun "difference", not an imperative.
    # A generic A-not-A rule and wider 别 prefixes were tried on 2026-11-21 and
    # dropped: they masked real negations across word boundaries (现在不在家,
    # 明明不明白, 知识别忘了, 距离别太远).
    r"区别|區別|特别|特別|告别|告別|"
    # User decision F6 2026-11-22: 冷不冷 is an A-not-A question ("are you
    # cold?"), not a negation that the translation must preserve.
    r"冷不冷|未婚妻|未婚夫|数不清|數不清|了不起|"
    r"性别(?=$|[选择選擇选選为為是：:，,。])|"
    r"性別(?=$|[选择選擇选選为為是：:，,。])|[无無]数|[无無]误|"
    r"管理不当|管理不當|感慨不已|拥挤不堪|擁擠不堪|不可抗力|无人机|無人機|"
    # These are lexical meanings, not a grammatical negation that must be
    # copied literally into Portuguese. Keep 不等 limited to the price-range
    # construction so ordinary 不等于 still requires a faithful negation.
    r"(?:价格|價格)[^。！？.!?\r\n]{0,12}几万不等|(?:价格|價格)[^。！？.!?\r\n]{0,12}幾萬不等"
)
_EN_SEMANTIC_NEG = re.compile(r"\b(?:nothing|nobody|nowhere|out of|sorry|shouldn't|isn't|wasn't|weren't|different|impossible|wrong|useless|disappeared|vanished|doubt|unable|hard to say)\b", re.I)
_PT_SEMANTIC_NEG = re.compile(
    r"\b(?:nada|ninguém|nenhum|desculp[ae]|sinto muito|sem tempo|deveria não|"
    r"imposs[ií]vel|diferent\w*|estranh\w*|anormal|errad\w*|incorret\w*|"
    r"in[uú]til\w*|entediad\w*|t[eé]dio|doente|ingrat\w*|desobedient\w*|"
    r"desconhec\w*|absurd\w*|distra[ií]d\w*|fora\s+de\s+si|"
    r"mal\s+(?:consegu\w*|podia|podes?|dava|d[aá])|em\s+v[aã]o|por\s+nada|"
    r"duvid\w*|desaparec\w*|sumiu|somem|falta\s+de|sem-vergonha|"
    r"rid[ií]cul\w*|complicad\w*|dif[ií]cil|desfavor[aá]vel|prejudicial|"
    r"inst[aá]vel|sabe-se\s+l[aá]|"
    r"passa\s+fome|comeu\s+pouco|em\s+sil[eê]ncio|"
    r"(?:pare|parem|paremos|parou|pararam|parar|pararem|pararmos|"
    r"deixe|deixem|deixemos|deixou|deixaram|deixar|deixarem|deixarmos)\s+de|"
    r"chega\s+de)\b",
    re.I,
)





# Pair lexical polarity with the same nominal/event expression. A matching
# adjective or quantifier elsewhere in the sentence is not evidence.
_PT_MANY = r"(?:muit[oa]s?|v[aá]ri[oa]s|divers[oa]s|numeros[oa]s|bastantes?)"
_COUNT_HEADS = (
    (r"(?:老主[顾顧]|[顾顧]客|客[户戶])", r"(?:clientes?|fregueses?)"),
    (r"(?:公司|企[业業])", r"(?:empresas?|companhias?)"),
    (r"(?:[员員]工|[员員]工人[员員])", r"(?:funcion[aá]ri[oa]s?|empregad[oa]s?)"),
    (r"(?:[决決]定)", r"(?:decis[oõ]es|decis[aã]o)"),
    (r"托", r"(?:falsos?\s+clientes?|clientes?\s+falsos?|figurantes?\s+contratados?)"),
    (r"(?:事情|事)", r"coisas"),
)
_PT_LEXICAL_NEGATION_EQUIVALENTS = [
    (
        re.compile(rf"(?:不少{source_head}|{source_head}(?:倒是|也|都|确实|確實|真是|并|並)?不少)"),
        re.compile(rf"\b{_PT_MANY}\s+(?:(?:dos|das|desses|dessas|antigos|antigas)\s+)*{target_head}\b", re.I),
        (re.compile(source_head), re.compile(rf"\b{target_head}\b", re.I)),
    )
    for source_head, target_head in _COUNT_HEADS
]
_PT_LEXICAL_NEGATION_EQUIVALENTS += [
    (
        re.compile(r"价格几万不等|價格幾萬不等"),
        re.compile(r"\b(?:varia\s+de\s+)?dezenas\s+de\s+milhares\b", re.I),
        (re.compile(r"价格|價格"), re.compile(r"\bdezenas\b", re.I)),
    ),
    (
        re.compile(r"绝不是小宇无能|絕不是小宇無能"),
        re.compile(r"\bxiaoyu\s+é\s+capaz\b", re.I),
        (re.compile(r"小宇"), re.compile(r"\bxiaoyu\b", re.I)),
    ),
    (
        re.compile(r"嫌弃我妹妹长得不好看|嫌棄我妹妹長得不好看"),
        re.compile(r"\b(?:ainda\s+)?(?:me\s+)?acham\s+(?:que\s+)?minha\s+irm[aã]\s+(?:mais\s+nov[oa]|caçul[oa])\s+(?:é\s+)?fei[oa]\b", re.I),
        (re.compile(r"妹妹"), re.compile(r"\birm[aã]\b", re.I)),
    ),
    (
        re.compile(r"(?:并|並)?不少[见見]"),
        re.compile(r"\b(?:n[aã]o\s+(?:(?:[eé]|era)\s+)?(?:rar[oa]|incomum)|comum|frequente)\b", re.I),
        False,
    ),
    (
        re.compile(r"[无無][数數](?:老百姓|[国國]民|市民)"),
        re.compile(r"\b(?:in[uú]mer[oa]s|incont[aá]veis)\s+(?:cidad[aã]os|pessoas)\b", re.I),
        (re.compile(r"(?:老百姓|[国國]民|市民)"), re.compile(r"\b(?:cidad[aã]os|pessoas)\b", re.I)),
    ),
    (
        re.compile(r"[无無][数數]人(?:[们們])?"),
        re.compile(r"\b(?:in[uú]mer[oa]s|incont[aá]veis)\s+(?:pessoas|indiv[ií]duos)\b", re.I),
        (re.compile(r"人(?:[们們])?"), re.compile(r"\b(?:pessoas|indiv[ií]duos)\b", re.I)),
    ),
    (
        re.compile(r"成立不久"),
        re.compile(r"\b(?:(?:fundad[oa]|criad[oa]|estabelecid[oa])\s+(?:h[aá]\s+pouco|recentemente|faz\s+pouco\s+tempo)|"
                   r"(?:recentemente\s+|rec[eé]m[-\s]+)(?:fundad[oa]|criad[oa]|estabelecid[oa]))\b", re.I),
        (re.compile(r"成立"), re.compile(r"\b(?:fundad[oa]|criad[oa]|estabelecid[oa])\b", re.I)),
    ),
    (
        # 无辜 = "inocente"; a denied "não é inocente" contradicts the source.
        re.compile(r"[无無]辜"),
        re.compile(r"\binocentes?\b", re.I),
        (re.compile(r"[无無]辜"), re.compile(r"\binocentes?\b", re.I)),
    ),
    (
        re.compile(r"不妨直[说說]"),
        re.compile(r"\b(?:pode(?:m)?\s+(?:dizer|falar)|diga(?:m)?)\s+(?:direto|francamente|abertamente)\b", re.I),
        False,
    ),
]
_PT_LEXICAL_NEGATION_EQUIVALENTS.append((
    re.compile(r"不到\s*(?P<age>\d+)\s*岁"),
    re.compile(r"\b(?:menos\s+de|abaixo\s+de)\s+(?P<age>\d+)\s+anos?\b", re.I),
    False,
))
for _source_head, _target_head in (
    (r"局面", r"(?:posi[cç][aã]o|situa[cç][aã]o|cen[aá]rio)"),
    (r"根基", r"(?:base|fundamentos?)"),
):
    _PT_LEXICAL_NEGATION_EQUIVALENTS.append((
        re.compile(rf"{_source_head}(?:也)?不[稳穩]"),
        re.compile(rf"\b{_target_head}\s+(?:(?:[eé]|era|est[aá]|estava|parece|muito)\s+)*"
                   r"(?:n[aã]o\s+(?:(?:[eé]|era|est[aá]|estava)\s+)?est[aá]vel|"
                   r"(?P<deny>n[aã]o\s+(?:(?:[eé]|era|est[aá]|estava)\s+)?)?"
                   r"(?:inst[aá]vel|inst[aá]veis|instabilidade|sem\s+estabilidade))\b", re.I),
        (re.compile(_source_head), re.compile(rf"\b{_target_head}\b", re.I)),
    ))
for _source_recipient, _target_recipient in (
    (r"我[们們]", r"(?:n[oó]s|a\s+gente)"),
    (r"他[们們]", r"eles"),
    (r"你[们們]", r"(?:voc[eê]s|v[oó]s)"),
    (r"您", r"voc[eê]"),
):
    _PT_LEXICAL_NEGATION_EQUIVALENTS.append((
        re.compile(rf"[对對]{_source_recipient}(?:也)?(?:极为|極為|很|非常)?不利(?!用|索)"),
        re.compile(r"\b(?:n[aã]o\s+(?:(?:[eé]|era)\s+)?favor[aá]vel|"
                   r"desfavor[aá]vel|desfavor[aá]veis|negativ[oa]s?|prejudici(?:al|ais))"
                   rf"\s+(?:para|a)\s+{_target_recipient}\b", re.I),
        (re.compile(_source_recipient), re.compile(rf"\b{_target_recipient}\b", re.I)),
    ))
_PT_LEXICAL_NEGATION_EQUIVALENTS.append((
    re.compile(r"(?:事故的?(?:概率|[风風][险險])|[风風][险險])翻倍不止"),
    re.compile(
        r"\b(?:risco|probabilidade)\s+"
        r"(?:(?:de|do|da|dos|das|na|no|nas|nos|a|o|em|obra|acidentes?|seguran[cç]a|"
        r"durante|constru[cç][aã]o|[eé]|ficou|fica|est[aá])\s+)*"
        r"(?P<deny>n[aã]o\s+)?(?:mais\s+(?:do\s+que|que)\s+(?:dobr\w*|duplic\w*)|"
        r"(?:dobr\w*|duplic\w*)\s+e\s+(?:ainda\s+)?mais)\b", re.I,
    ),
    (re.compile(r"(?:事故的?(?:概率|[风風][险險])|[风風][险險])"),
     re.compile(r"\b(?:risco|probabilidade)\b", re.I)),
))
_PT_LEXICAL_NEGATION_EQUIVALENTS.extend([
    (
        re.compile(r"我怎么舍得不要你|怎么舍得不要你"),
        re.compile(r"\bcomo\s+(?:eu\s+)?poderia\s+abrir\s+m[aã]o\s+de\s+voc[eê]\b", re.I),
        False,
    ),
    (
        re.compile(r"不认账"),
        re.compile(r"\b(?:negar|negando|negou|recusar-se\s+a\s+assumir|n[aã]o\s+assumir)\b", re.I),
        False,
    ),
    (
        re.compile(r"工作都快没了"),
        re.compile(r"\bquase\s+perdeu\s+o\s+emprego\b", re.I),
        (re.compile(r"工作"), re.compile(r"\bemprego\b", re.I)),
    ),
    (
        re.compile(r"想反悔都来不及"),
        re.compile(r"\btarde\s+demais\s+para\s+voltar\s+atr[aá]s\b", re.I),
        False,
    ),
    (
        re.compile(r"终于可以不要我了"),
        re.compile(r"\b(?:se\s+livrar\s+de\s+mim|viver\s+sem\s+mim|me\s+deixar\s+para\s+tr[aá]s)\b", re.I),
        False,
    ),
    (
        re.compile(r"连事业都不要"),
        re.compile(r"\b(?:abriu|abre|abrir|desistiu|desiste|desistir)\s+m[aã]o\s+(?:at[eé]\s+)?(?:da\s+)?carreira\b", re.I),
        False,
    ),
    (
        re.compile(r"敢不管"),
        re.compile(r"\b(?:ousa|se\s+atreve\s+a|tem\s+coragem\s+de)\s+(?:me\s+)?ignor(?:ar|a)\b", re.I),
        False,
    ),
    (
        # 不敢做孕检 is "didn't dare to get prenatal care"; temeu fazer is
        # the same meaning without an explicit Portuguese negation.
        re.compile(r"不敢做孕检"),
        re.compile(r"\btemeu\s+fazer\s+o\s+pr[eé]-natal\b", re.I),
        False,
    ),
    (
        re.compile(r"什么都没了"),
        re.compile(r"\b(?:perde(?:u|r[aá])\s+tudo|n[aã]o\s+restar[aá]?\s+nada|ficar[aá]?\s+sem\s+nada)\b", re.I),
        False,
    ),
])
_PT_LEXICAL_EQUIVALENT_DENIAL = re.compile(
    r"\b(?:n[aã]o|nunca|jamais|sem)\s+"
    r"(?:(?:[eé]|era|foi|s[aã]o|est[aá]|estava|h[aá]|tem|t[eê]m|existem)\s+)?"
    r"(?:muito\s+|nada\s+)?$", re.I,
)
_LEXICAL_CLAUSE_BREAK = re.compile(r"[,;.!?，。！？；\n]")


def _same_lexical_clause(
    source: str, target: str, source_start: int, target_start: int,
    anchors: tuple[re.Pattern[str], re.Pattern[str]] | None = None,
) -> bool:
    """Require corresponding clauses and a unique local nominal/event referent."""
    source_breaks = [m.start() for m in _LEXICAL_CLAUSE_BREAK.finditer(source.rstrip(" ,;.!?，。！？；\n"))]
    target_breaks = [m.start() for m in _LEXICAL_CLAUSE_BREAK.finditer(target.rstrip(" ,;.!?，。！？；\n"))]
    source_index = sum(p < source_start for p in source_breaks)
    target_index = sum(p < target_start for p in target_breaks)
    if len(source_breaks) != len(target_breaks) or source_index != target_index:
        return False
    if anchors:
        source_begin = source_breaks[source_index - 1] + 1 if source_index else 0
        target_begin = target_breaks[target_index - 1] + 1 if target_index else 0
        source_end = source_breaks[source_index] if source_index < len(source_breaks) else len(source)
        target_end = target_breaks[target_index] if target_index < len(target_breaks) else len(target)
        return (len(list(anchors[0].finditer(source[source_begin:source_end]))) == 1
                and len(list(anchors[1].finditer(target[target_begin:target_end]))) == 1)
    return True


# User decision F6 2026-11-22 (hIH2hRwSzME en-US): English antonyms count as a
# preserved negation only when the source has the matching negated Chinese
# form. Each source occurrence consumes one target antonym, so any other
# negation in the source still needs its own English marker.
_EN_LEXICAL_NEGATION_EQUIVALENTS = (
    (re.compile(r"不[稳穩](?:定)?"), re.compile(r"\b(?:unstable|instabilit(?:y|ies)|unsteady)\b", re.I)),
    (re.compile(r"不完整"), re.compile(r"\bincomplete\b", re.I)),
    (re.compile(r"[没沒]了(?!解)"), re.compile(r"\b(?:gone|lost)\b", re.I)),
    (re.compile(r"不利(?!用|索)"), re.compile(r"\b(?:bad|unfavou?rable|against)\b", re.I)),
)
_TYPOGRAPHIC_APOSTROPHES = str.maketrans({"’": "'", "‘": "'"})


def _en_lexical_negation_remainders(source: str, translated: str) -> tuple[str, str]:
    remaining_source = source
    remaining_target = translated.translate(_TYPOGRAPHIC_APOSTROPHES)
    for source_pattern, target_pattern in _EN_LEXICAL_NEGATION_EQUIVALENTS:
        for source_match in list(source_pattern.finditer(remaining_source)):
            target_match = target_pattern.search(remaining_target)
            if target_match is None:
                break
            a, b = source_match.span()
            remaining_source = remaining_source[:a] + " " * (b - a) + remaining_source[b:]
            a, b = target_match.span()
            remaining_target = remaining_target[:a] + " " * (b - a) + remaining_target[b:]
    return remaining_source, remaining_target


def _lexical_negation_remainders(source: str, translated: str, language: str) -> tuple[str, str, bool]:
    """Consume one matching nominal/event equivalent without masking other denials."""
    if str(language).casefold().startswith("en"):
        return (*_en_lexical_negation_remainders(source, translated), False)
    if not str(language).casefold().startswith("pt"):
        return source, translated, False
    remaining_source, remaining_target = source, translated
    if re.search(r"[?？]\s*[\"'”’）)]*$", translated.strip()):
        particle = re.search(
            r"(?:的\s*(?P<polar>不)|(?P<rhetorical>不)成)\s*[。！？!?…]*$",
            remaining_source,
        )
        if particle:
            start, end = particle.span("polar" if particle.group("polar") else "rhetorical")
            remaining_source = remaining_source[:start] + " " * (end - start) + remaining_source[end:]
    denied_equivalent = False
    for source_pattern, target_pattern, anchors in _PT_LEXICAL_NEGATION_EQUIVALENTS:
        unique_reference = bool(anchors and len(list(anchors[0].finditer(source))) == 1
                                and len(list(anchors[1].finditer(translated))) == 1)
        for source_match in list(source_pattern.finditer(remaining_source)):
            target_match = next((
                match for match in target_pattern.finditer(remaining_target)
                if not anchors or unique_reference or _same_lexical_clause(
                    source, translated, source_match.start(), match.start(), anchors
                )
            ), None)
            if target_match is None:
                continue
            denied_equivalent |= bool(
                target_match.groupdict().get("deny")
                or _PT_LEXICAL_EQUIVALENT_DENIAL.search(remaining_target[:target_match.start()])
            )
            a, b = source_match.span()
            remaining_source = remaining_source[:a] + " " * (b - a) + remaining_source[b:]
            a, b = target_match.span()
            remaining_target = remaining_target[:a] + " " * (b - a) + remaining_target[b:]
    # A lexical polarity expression that no paired equivalent discharged is
    # itself unresolved: 不少/无数 are lexicalized, so the grammatical check
    # below cannot see them, and a semantic antonym elsewhere in the target
    # (instável/desfavorável for another referent) must not discharge it.
    # An explicit Portuguese negation may still express the same polarity
    # in other words (não são poucos clientes), so it remains an escape.
    unresolved_equivalent = any(
        source_pattern.search(remaining_source)
        for source_pattern, _target_pattern, _anchors in _PT_LEXICAL_NEGATION_EQUIVALENTS
    )
    conflict = (
        (denied_equivalent and not _has_grammatical_negation(remaining_source))
        or (unresolved_equivalent and not _PT_NEG.search(remaining_target))
    )
    return remaining_source, remaining_target, conflict


def _has_grammatical_negation(source: str) -> bool:
    return bool(_SOURCE_NEG.search(_LEXICALIZED_NEG.sub("", source)))
_PT_NEG = re.compile(r"\b(?:não|nunca|jamais|nem|sem|n[ãa]{2,}o+)\b", re.I)
# User decision F6 2026-11-22: complete English negation lexicon. Callers
# fold typographic apostrophes (U+2019/U+2018) to ASCII before matching.
_EN_NEG = re.compile(
    r"\b(?:not|no|n[o]{2,}|never|without|cannot|"
    r"(?:does|do|did|could|would|should|is|are|was|were|has|have|had|wo|ca|ai)n't|"
    r"nobody|nothing|none|no\s+one|neither|nor)\b", re.I,
)
_PT_WRITTEN_CARDINAL = re.compile(
    r"\b(?:mil|zero|dois|duas|tr[eê]s|quatro|cinco|seis|sete|oito|nove|dez|onze|doze|treze|catorze|quatorze|quinze|dezesseis|dezessete|dezassete|dezoito|dezenove|vinte|trinta|quarenta|cinquenta|sessenta|setenta|oitenta|noventa|cem|cento|duzent[oa]s?|trezent[oa]s?|quatrocent[oa]s?|quinhent[oa]s?|seiscent[oa]s?|setecent[oa]s?|oitocent[oa]s?|novecent[oa]s?)\b",
    re.I,
)
_EN_WRITTEN_CARDINAL = re.compile(
    r"\b(?:zero|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)\b",
    re.I,
)
_PT_WRITTEN_ORDINALS = {
    1: re.compile(r"\bprimeir[oa]s?\b", re.I),
    2: re.compile(r"\bsegund[oa]s?\b", re.I),
    3: re.compile(r"\bterceir[oa]s?\b", re.I),
    4: re.compile(r"\bquart[oa]s?\b", re.I),
    5: re.compile(r"\bquint[oa]s?\b", re.I),
    6: re.compile(r"\bsext[oa]s?\b", re.I),
    7: re.compile(r"\bs[eé]tim[oa]s?\b", re.I),
    8: re.compile(r"\boitav[oa]s?\b", re.I),
    9: re.compile(r"\bnon[oa]s?\b", re.I),
    10: re.compile(r"\bd[eé]cim[oa]s?\b", re.I),
}
_EN_WRITTEN_ORDINALS = {
    1: re.compile(r"\bfirst\b", re.I),
    2: re.compile(r"\bsecond\b", re.I),
    3: re.compile(r"\bthird\b", re.I),
    4: re.compile(r"\bfourth\b", re.I),
    5: re.compile(r"\bfifth\b", re.I),
    6: re.compile(r"\bsixth\b", re.I),
    7: re.compile(r"\bseventh\b", re.I),
    8: re.compile(r"\beighth\b", re.I),
    9: re.compile(r"\bninth\b", re.I),
    10: re.compile(r"\btenth\b", re.I),
}


def _has_matching_single_source_ordinal(
    source: str,
    translated: str,
    source_values: list[float],
    target_language: str,
) -> bool:
    source_text = str(source or "")
    ordinals = [int(value) for value in re.findall(r"第(\d+)", source_text)]
    # Game/story role labels such as 4号男主 are commonly rendered as an
    # ordinal role ("quarto protagonista"), not a cardinal "4".
    ordinals.extend(
        int(match.group("number"))
        for match in re.finditer(r"(?P<number>\d+)[号號](?=(?:男主|女主|主角))", source_text)
    )
    if len(source_values) != 1 or len(ordinals) != 1 or source_values[0] != ordinals[0]:
        return False
    # NFKC folds Portuguese 13º/13ª to 13o/13a. Preserve numeric ordinals
    # above ten as ordinals instead of reporting a missing cardinal number.
    target_folded = _ascii_fold(str(translated or ""))
    numeric_ordinal = re.search(r"(?<!\w)(\d+)(?:o|a|st|nd|rd|th)(?!\w)", target_folded)
    if numeric_ordinal and int(numeric_ordinal.group(1)) == ordinals[0]:
        return True
    language = str(target_language or "").casefold()
    patterns = _PT_WRITTEN_ORDINALS if language.startswith("pt") else _EN_WRITTEN_ORDINALS
    pattern = patterns.get(ordinals[0])
    return bool(pattern and pattern.search(str(translated or "")))


_HAN = re.compile(r"[\u3400-\u9fff]")


def _parse_numeric_token(token: str, target_language: str, *, source: bool = False) -> float:
    value = str(token)
    language = str(target_language or "").casefold()
    if source and re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", value):
        return float(value.replace(",", ""))
    separators = {character for character in value if character in ".,"}
    if not separators:
        return float(value)
    if len(separators) > 1:
        # With both separators present, the one written last is the decimal mark.
        decimal_separator = "," if value.rfind(",") > value.rfind(".") else "."
        whole, fraction = value.rsplit(decimal_separator, 1)
        whole = whole.replace(".", "").replace(",", "")
        return float(f"{whole}.{fraction}")
    separator = next(iter(separators))
    groups = value.split(separator)
    if len(groups) > 2 and all(len(group) == 3 for group in groups[1:]):
        return float("".join(groups))
    before, after = groups[0], groups[-1]
    localized_grouping = (
        (language.startswith("pt") and separator == ".")
        or (language.startswith("en") and separator == ",")
    )
    if localized_grouping and len(after) == 3 and not before.startswith("0"):
        return float(before + after)
    return float(f"{before}.{after}")


def _normalized_numbers(text: str, target_language: str, *, source: bool) -> list[float]:
    text = str(text or "")
    language = str(target_language or "").casefold()
    values: list[float] = []
    hybrid_spans: list[tuple[int, int]] = []
    classified_spans: list[tuple[int, int]] = []
    if source:
        scale_values = {
            "千": 1_000,
            "万": 10_000,
            "萬": 10_000,
            "亿": 100_000_000,
            "億": 100_000_000,
            "万亿": 1_000_000_000_000,
            "萬億": 1_000_000_000_000,
        }
        for classified in _ARABIC_CLASSIFIED_SCALE.finditer(text):
            base = _parse_numeric_token(classified.group("number"), language, source=True)
            values.append(base * scale_values[classified.group("scale")])
            classified_spans.append(classified.span())
        for hybrid in _HYBRID_WAN.finditer(text):
            if re.match(r"\s*[查茬]", text[hybrid.end():]):
                continue
            base = _parse_numeric_token(hybrid.group("base"), language, source=True)
            if base is None:
                continue
            values.append(base * 10_000 + int(hybrid.group("tail")) * 1_000)
            hybrid_spans.append(hybrid.span())
    for match in _NUM.finditer(str(text or "")):
        if source and any(
            start <= match.start() and match.end() <= end
            for start, end in (*hybrid_spans, *classified_spans)
        ):
            continue
        value = _parse_numeric_token(match.group(), language, source=source)
        tail = str(text or "")[match.end():]
        if source:
            if re.match(r"\s*[查茬]", tail):
                continue
            scale = re.match(r"\s*(?:多)?([千万萬亿億])", tail)
            if scale:
                scale_value = {
                    "千": 1_000,
                    "万": 10_000,
                    "萬": 10_000,
                    "亿": 100_000_000,
                    "億": 100_000_000,
                }[scale.group(1)]
                value *= scale_value
        elif language.startswith("pt"):
            if re.match(r"\s*milh(?:ão|ao|ões|oes)\b", tail, re.IGNORECASE):
                value *= 1_000_000
            elif re.match(r"\s*mil\b", tail, re.IGNORECASE):
                value *= 1_000
            elif re.match(r"\s*bilh(?:ão|ao|ões|oes)\b", tail, re.IGNORECASE):
                value *= 1_000_000_000
        elif language.startswith("en"):
            if re.match(r"\s*millions?\b", tail, re.IGNORECASE):
                value *= 1_000_000
            elif re.match(r"\s*thousands?\b", tail, re.IGNORECASE):
                value *= 1_000
            elif re.match(r"\s*billions?\b", tail, re.IGNORECASE):
                value *= 1_000_000_000
        values.append(round(value, 6))
    return sorted(values)


_ZH_CALENDAR_MONTH = re.compile(
    r"(?<!\d)(?P<month>0?[1-9]|1[0-2])月(?:份)?"
    r"(?=\s*(?:中旬|上旬|下旬|初|底|末|几日|幾日|几号|幾號|的|之后|之後|之前|前|后|後|[，,。.!！？!?;；]|$))"
)
_PT_MONTHS = (
    "janeiro", "fevereiro", "marco", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)
_EN_MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)


def _mask_translated_calendar_months(source: str, translated: str, target_language: str) -> str:
    """Mask only Chinese month numerals that the target renders as that month name."""
    language = str(target_language or "").casefold()
    month_names = _PT_MONTHS if language.startswith("pt") else _EN_MONTHS if language.startswith("en") else ()
    if not month_names:
        return source
    folded_target = _ascii_fold(str(translated or ""))
    chars = list(str(source or ""))
    for match in _ZH_CALENDAR_MONTH.finditer(str(source or "")):
        month = int(match.group("month"))
        if re.search(rf"\b{re.escape(month_names[month - 1])}\b", folded_target):
            chars[match.start():match.end()] = " " * (match.end() - match.start())
    return "".join(chars)


_ZH_DISCOUNT = re.compile(r"打\s*(?P<factor>[1-9一二三四五六七八九])\s*折")
_ZH_DISCOUNT_DIGITS = {str(value): value for value in range(1, 10)} | {
    glyph: index for index, glyph in enumerate("一二三四五六七八九", 1)
}
_PT_EXPLICIT_DISCOUNT = re.compile(
    r"(?:(?P<before>\d+(?:[.,]\d+)?)\s*%\s*(?:de\s+)?desconto\b|"
    r"\bdesconto\s+(?:de\s+)?(?P<after>\d+(?:[.,]\d+)?)\s*%)", re.I,
)


def _normalize_discount_source_for_explicit_target(
    source: str, translated: str, target_language: str,
) -> str:
    """Compare 打X折 as the explicitly translated discount percentage, when present."""
    if not str(target_language or "").casefold().startswith("pt"):
        return source
    target = _ascii_fold(str(translated or ""))
    target_discount = _PT_EXPLICIT_DISCOUNT.search(target)
    if not target_discount:
        return source
    observed = target_discount.group("before") or target_discount.group("after")
    try:
        observed_value = float(observed.replace(",", "."))
    except (AttributeError, ValueError):
        return source
    def replace(match: re.Match[str]) -> str:
        paid_percent = _ZH_DISCOUNT_DIGITS[match.group("factor")] * 10
        discount_percent = 100 - paid_percent
        if abs(observed_value - discount_percent) <= 0.000001:
            return f"{discount_percent}%"
        return match.group(0)

    return _ZH_DISCOUNT.sub(replace, str(source or ""))


def _normalized_target_numbers(text: str, target_language: str) -> list[float]:
    """Normalize Portuguese distance units before comparing numeric anchors."""
    if not str(target_language or "").casefold().startswith("pt"):
        return _normalized_numbers(text, target_language, source=False)
    from novelfinder.services.translation_chinese_written_numbers import _DISTANCE_NUM

    folded = _ascii_fold(str(text or ""))
    remaining = list(folded)
    distances: list[float] = []
    for match in _DISTANCE_NUM.finditer(folded):
        amounts = _normalized_numbers(match.group(), target_language, source=False)
        if len(amounts) != 1:
            continue
        factor = 1_000 if match.group("unit") in {"quilometro", "quilometros", "km", "kms"} else 1
        distances.append(round(amounts[0] * factor, 6))
        remaining[match.start():match.end()] = " " * (match.end() - match.start())
    return sorted([*_normalized_numbers("".join(remaining), target_language, source=False), *distances])


def _written_numeric_values(text: str, target_language: str) -> list[float]:
    """Parse target-language cardinal phrases so they can match digit anchors."""
    language = str(target_language or "").casefold()
    words = _PT_NUMBER_WORDS if language.startswith("pt") else _EN_NUMBER_WORDS
    conjunctions = {"e"} if language.startswith("pt") else {"and"}
    scales = (
        {"mil", "milhao", "milhoes", "bilhao", "bilhoes", "trilhao", "trilhoes"}
        if language.startswith("pt")
        else {"hundred", "thousand", "million", "billions", "billion", "millions", "thousands", "trillion", "trillions"}
    )
    allowed = set(words) | conjunctions | scales
    folded = _ascii_fold(text)
    tokens = list(re.finditer(r"[a-z]+", folded))
    output: list[float] = []
    index = 0
    while index < len(tokens):
        if tokens[index].group() not in allowed:
            index += 1
            continue
        end = index + 1
        while (
            end < len(tokens)
            and tokens[end].group() in allowed
            and re.fullmatch(r"[\s-]+", folded[tokens[end - 1].end():tokens[end].start()])
        ):
            end += 1
        phrase = [token.group() for token in tokens[index:end]]
        if any(token in words or token in scales for token in phrase):
            value = _parse_target_number_words(phrase, target_language)
            if value is not None:
                output.append(float(value))
        index = end
    return output


def contextual_source_review_signals(
    source: str,
    *,
    context_before: str = "",
    context_after: str = "",
) -> list[str]:
    """Reject a high-confidence 金/斤 source conflict supported by nearby evidence.

    This does not rewrite the source. It only blocks acceptance so an audio-backed
    source-recovery step can resolve a likely ASR unit substitution.
    """
    source_text = str(source or "").strip()
    if "金" not in source_text or "斤" in source_text:
        return []
    amounts = re.findall(r"(?<!\d)(\d+)\s*[万萬]\s*金", source_text)
    if not amounts or not re.search(r"半(?:个|個)?月", source_text):
        return []
    context = "\n".join((str(context_before or ""), str(context_after or "")))
    same_mass_amount = any(
        re.search(rf"(?<!\d){re.escape(amount)}\s*[万萬]\s*斤", context)
        for amount in amounts
    )
    daily_grain_consumption = bool(
        re.search(
            r"(?:一天|每天|每日).{0,8}吃.{0,8}\d+\s*(?:多)?[万萬]\s*斤",
            context,
        )
    )
    grain_context = bool(re.search(r"[粮糧军軍捐前线線]", context))
    if same_mass_amount and daily_grain_consumption and grain_context:
        return [
            "fidelidade_semantica_origem (possivel conflito ASR 金/斤; exige confirmacao por audio)"
        ]
    return []


def review_signals(
    source: str,
    translated: str,
    *,
    target_language: str,
    context_before: str = "",
    context_after: str = "",
) -> list[str]:
    """Return warnings for automatic accept/reject and repair; never mutate text."""
    source, translated = str(source or "").strip(), str(translated or "").strip()
    target = str(target_language or "").casefold()
    if not source:
        return []
    if not translated:
        return ["missing_translation", *contextual_source_review_signals(
            source, context_before=context_before, context_after=context_after
        )]
    issues: list[str] = contextual_source_review_signals(
        source, context_before=context_before, context_after=context_after
    )
    from novelfinder.services.translation_auction_numbers import (
        auction_call_issues, auction_numeric_target, contextual_numeric_source,
    )
    numeric_source, auction_call = contextual_numeric_source(
        source, target_language=target_language, context_before=context_before, context_after=context_after,
    )
    issues.extend(auction_call_issues(auction_call, translated))
    from novelfinder.services.translation_quantity_guard import _numeric_comparison_texts
    # A verified auction call is an ordinal in the target ("primeira chamada")
    # but a cardinal quantity in the numeric source view ("一次"); expose the
    # already-verified call as a cardinal so both audits compare the same facts.
    numeric_source, numeric_target, numeric_context_issues = _numeric_comparison_texts(
        numeric_source, auction_numeric_target(auction_call, translated),
        context_before=context_before, context_after=context_after,
    )
    numeric_source = _mask_translated_calendar_months(
        numeric_source, numeric_target, target_language,
    )
    numeric_source = _normalize_discount_source_for_explicit_target(
        numeric_source, translated, target_language,
    )
    issues.extend(numeric_context_issues)
    # User decision 2026-11-22 (segment 911 of hIH2hRwSzME): an exact Chinese
    # copy of a Chinese source cannot change a magnitude, so the source-only
    # rewrites of the quantity guard (十几万 -> "more than 100000") must not be
    # reported against the identical text. Mirrors same_language_han_copy in
    # subtitle_quality.quality_issues. Any edit, or any other target, stays audited.
    if (
        numeric_context_issues
        and source == translated
        and re.match(r"zh(?:$|[-_])", target.strip()) is not None
        and re.search(r"[㐀-鿿]", source) is not None
    ):
        del issues[len(issues) - len(numeric_context_issues):]
    if source != translated:
        written_number_audit = False
        if target.startswith("pt"):
            from novelfinder.services.translation_chinese_written_numbers import (
                _matched_doubling_factors, _source_numeric_values,
                audit_written_zh_to_pt, written_zh_values,
            )
            written_number_audit = bool(written_zh_values(numeric_source))
            issues.extend(audit_written_zh_to_pt(numeric_source, numeric_target))
        originals = _NUM.findall(numeric_source)
        # Mixed source mentions are compared together by the written audit.
        if originals and not written_number_audit:
            source_values = (
                _source_numeric_values(numeric_source)
                if target.startswith("pt")
                else _normalized_numbers(numeric_source, target_language, source=True)
            )
            numeric_target_values = _normalized_target_numbers(numeric_target, target_language)
            written_target_values = _written_numeric_values(numeric_target, target_language)
            if target.startswith("pt"):
                written_target_values.extend(
                    _matched_doubling_factors(numeric_source, numeric_target)
                )
            target_values = [*numeric_target_values, *written_target_values]
            written_cardinal = (
                bool(_PT_WRITTEN_CARDINAL.search(translated))
                if target.startswith("pt")
                else bool(_EN_WRITTEN_CARDINAL.search(translated))
                if target.startswith("en")
                else False
            )
            matching_written_ordinal = _has_matching_single_source_ordinal(
                source, translated, source_values, target_language
            )
            missing_all_numbers = not target_values and not written_cardinal and not matching_written_ordinal
            unmatched_source_values = list(source_values)
            unmatched_target_value = False
            for target_value in numeric_target_values:
                match_index = next((
                    index for index, source_value in enumerate(unmatched_source_values)
                    if abs(source_value - target_value)
                    <= max(0.01, max(abs(source_value), abs(target_value)) * 0.000001)
                ), None)
                if match_index is None:
                    unmatched_target_value = True
                else:
                    unmatched_source_values.pop(match_index)
            for target_value in written_target_values:
                match_index = next((
                    index for index, source_value in enumerate(unmatched_source_values)
                    if abs(source_value - target_value)
                    <= max(0.01, max(abs(source_value), abs(target_value)) * 0.000001)
                ), None)
                if match_index is not None:
                    unmatched_source_values.pop(match_index)
            if matching_written_ordinal and unmatched_source_values:
                unmatched_source_values.pop(0)
            mismatched_numeric_anchors = bool(
                source_values and (unmatched_source_values or unmatched_target_value)
            )
            if missing_all_numbers or mismatched_numeric_anchors:
                # The deterministic quantity gate already compares exact
                # magnitudes, multiplicity, and named units. Use it to rule
                # out false custom-audit mismatches caused by Chinese mixed
                # scale notation (for example 6亿4千万 == 640 milhões).
                # This only suppresses the advisory when both parsers found
                # quantities and the canonical gate reports no discrepancy.
                canonical_match = False
                if mismatched_numeric_anchors:
                    from novelfinder.services.translation_quantity_guard import (
                        _extract_quantities, quantity_fidelity_issues,
                    )
                    canonical_source = _extract_quantities(numeric_source)
                    canonical_target = _extract_quantities(numeric_target)
                    canonical_match = bool(
                        canonical_source and canonical_target
                        and not quantity_fidelity_issues(
                            numeric_source, numeric_target,
                            context_before=context_before, context_after=context_after,
                        )
                    )
                if missing_all_numbers or (mismatched_numeric_anchors and not canonical_match):
                    issues.append("number_mismatch_review")
        # Keep this fixed Chinese price-range idiom intact for its lexical
        # pairing; the numeric comparison text deliberately masks 几万 first.
        negation_input = (
            source if target.startswith("pt") and re.search(r"价格[几幾]万不等|價格[几幾]萬不等", source)
            else numeric_source
        )
        negation_source, negation_target, lexical_conflict = _lexical_negation_remainders(
            negation_input, translated, target_language,
        )
        if lexical_conflict or (_has_grammatical_negation(negation_source) and (
            (target.startswith("pt") and not (_PT_NEG.search(negation_target) or _PT_SEMANTIC_NEG.search(negation_target))) or
            (target.startswith("en") and not (_EN_NEG.search(negation_target) or _EN_SEMANTIC_NEG.search(negation_target)))
        )):
            from novelfinder.services.translation_semantic_constraints import rhetorical_palace_knowledge_preserved
            if lexical_conflict or not rhetorical_palace_knowledge_preserved(source, translated, target_language=target_language):
                issues.append("possible_negation_omission_review")
        issues.extend(financial_fidelity_issues(source, translated, target_language=target_language))
        issues.extend(semantic_fidelity_issues(source, translated, target_language=target_language))
    if (target.startswith("pt") or target.startswith("en")) and len(_HAN.findall(translated)) >= 3:
        issues.append("han_text_remaining_review")
    if len(source) >= 12 and len(translated) <= 2:
        issues.append("possible_truncation_review")
    return issues


def scan_segments(segments: list[dict[str, Any]], *, target_language: str) -> dict[str, Any]:
    flagged = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        source = str(segment.get("text") or segment.get("source_text") or "")
        target = str(segment.get("translated_text") or "")
        issues = review_signals(source, target, target_language=target_language)
        if issues:
            flagged.append({"id": segment.get("id"), "issues": issues})
    return {"checked": len(segments), "flagged": len(flagged), "items": flagged}
