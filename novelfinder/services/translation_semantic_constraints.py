"""High-confidence source constraints for local audiovisual translation."""
from __future__ import annotations

import re
import unicodedata


# An idiomatic Chinese rhetorical question: "Once (someone) enters the
# palace, won't they know?" communicates a *positive* future discovery.
# Only this source construction is treated as a known rhetorical negation.
_RHETORICAL_PALACE_KNOWING = re.compile(
    r"(?:进(?:了)?宫|進(?:了)?宮|入[宫宮])不就(?:知道|明白|晓得)"
)
_TARGET_EXPLICIT_NEGATION = re.compile(r"\b(?:nao|nunca|jamais|nem|sem)\b")
_MARQUIS_SOURCE_TITLE = re.compile(r"(?:侯爷|本侯|侯爵|永昌侯|永定侯)")
_HOUFU_WRONG_TARGET = re.compile(
    r"\b(?:conde|condado|houfu|hou\s+fu)\b"
    r"|\b(?:casa|mans[aã]o|resid[eê]ncia|pal[aá]cio|solar|fam[ií]lia)\s+"
    r"(?:(?:do|da|dos|das|de)\s+)?(?:senhor(?:io|ia)?|senhora)\s+hou(?:s)?\b"
    r"|\b(?:casa|mans[aã]o|resid[eê]ncia|pal[aá]cio|solar|fam[ií]lia)\s+"
    r"(?:(?:do|da|dos|das|de)\s+)?hou(?:s)?\b"
    r"|\b(?:senhor(?:io|ia)?|senhora)\s+hou(?:s)?\b"
    r"|\b(?:yongchang|yongding)\s*hou\b"
    r"|\b(?:house|manor|estate|residence|mansion)\s+of\s+hou(?:s)?\b"
    r"|\bhou(?:s)?[’']s\s+(?:house|manor|estate|residence|mansion)\b"
    r"|\bhou(?:s)?\s+(?:house|manor|estate|residence|mansion)\b"
    r"|\b(?:count|earl)(?:['’]s)?\s+(?:household|house|manor|estate|residence|mansion)\b"
    r"|\b(?:household|house|manor|estate|residence|mansion)\s+of\s+(?:the\s+)?(?:count|earl)\b",
    re.IGNORECASE,
)
_EMPHATIC_IDENTITY_SOURCE = re.compile(r"(?:她|他|她们|他们|她們|他們|这|這|那|我|你|您)才是")
_EXPLICIT_BIRTH_ORDER_SOURCE = re.compile(
    r"(?:嫡长|嫡長|长女|長女|大女儿|大女兒|大小姐|长姐|長姐|大姐|大哥|第[一1])"
)
_FALSE_BIRTH_ORDER_TARGET = re.compile(
    r"\b(?:primogenit[oa]s?|filh[oa]s?\s+mais\s+velh[oa]s?|primeir[oa]s?\s+filh[oa]s?|"
    r"eldest|oldest|firstborn|first[- ]born|first\s+daughter)\b",
    re.IGNORECASE,
)
_HISTORICAL_QIN_AND_PAINTING = re.compile(
    r"侯府.*(?:学琴|學琴).*(?:学画|學畫)|侯府.*(?:学画|學畫).*(?:学琴|學琴)"
)
_WRONG_QIN_INSTRUMENT_TARGET = re.compile(r"\b(?:violin|violinos|violino|fiddle|fiddles)\b", re.IGNORECASE)
_MARQUIS_HOUSEHOLD_YOUNG_LADY_SOURCE = re.compile(r"侯府.*(?:千金|小姐|姑娘|嫡女|大小姐)")
_RHETORICAL_HOUFU_ECHO_SOURCE = re.compile(r"(?:还有没有侯府|還有沒有侯府)")
_MULTIPLE_HOUFU_TARGET = re.compile(
    r"\bmais\s+(?:casas?|familias?)\s+(?:de\s+)?marques\b"
    r"|\bmore\s+(?:marquis|marquess)\s+(?:houses|households|estates)\b",
    re.IGNORECASE,
)
_MARQUIS_HEIRESS_SOURCE = re.compile(r"(?:侯府.*嫡女|嫡女.*侯府)")
_JEALOUS_BY_NATURE_SOURCE = re.compile(r"(?:嫉妒成性|妒忌成性)")
_ELDEST_YOUNG_LADY_SOURCE = re.compile(r"大小姐")
_RELY_ON_MARQUIS_HOUSEHOLD_SOURCE = re.compile(
    r"靠.{0,8}侯府.{0,8}(?:帮|幫).{0,8}(?:当上|當上|成为|成為|成了).{0,5}皇帝"
)
_ANCESTRAL_HALL_PENITENCE_SOURCE = re.compile(
    r"(?:出|离开|離開).{0,8}祠堂.*(?:磕头|磕頭).*(?:认错|認錯)"
)
_FIVE_MEALS_NOT_NEW_SOURCE = re.compile(r"一天吃五顿都不新鲜")
_IMPERIAL_DAILY_AFFAIRS = re.compile(
    r"\u965b\u4e0b[\s,，。！？!?、:：]{0,3}\u65e5\u7406[\u4e07\u842c][\u673a\u6a5f]"
)
_YOUNG_LADY_REASSURE = re.compile(
    r"\u59d1\u5a18[\s,，。！？!?、:：]{0,3}\u653e\u5fc3"
)
_TRUE_ENOUGH = re.compile(
    r"\u771f[\s,，。！？!?、:：]{0,3}[\u591f\u5920]\u4e86"
)
_WAIVE_FORMALITIES = re.compile(
    r"\u514d[\s,，。！？!?、:：]{0,3}\u4e86[\s,，。！？!?、:：]{0,3}\u514d[\s,，。！？!?、:：]{0,3}\u4e86"
)
_ISOLATED_HA = re.compile(r"^\s*\u54c8[\s，。！？!?、,:：]*$")
_RIPENS_IN_SEVEN_DAYS = re.compile(r"\u4e03\u5929\u5c31\u719f")
_REPLY_TO_MAJESTY = re.compile(r"\u56de[\s,，。！？!?、:：]{0,3}\u965b\u4e0b")
_COURT_EUNUCH_ADDRESS = re.compile(
    r"(?:多(?:谢|謝)[\s,，。！？!?、:：]{0,3}公公|王公公|^\s*公公(?=[，。！？!?、:：\s]))"
)
_ELDER_MAID_TITLE = re.compile(r"(?:\u5b37\u5b37|\u5b24\u5b24)")
_FAILURE_BECOMES_MARTYR = re.compile(r"\u4e0d\u6210\u529f\u4fbf\u6210\u4ec1")
_PLANTING_CAPACITY_LIMIT = re.compile(
    r"\u518d\u591a(?:\u4e5f|\u90fd)(?:\u79cd|\u7a2e)(?:\u4e0d\u8fc7\u6765|\u4e0d\u5b8c|\u4e0d\u76e1)"
)
_LITERATI_SOURCE = re.compile(r"[\u4e66\u66f8]\u751f")
_CHINESE_MASS_UNIT = re.compile(r"\u65a4")
_CHINESE_LAND_UNIT = re.compile(r"[\u4ea9\u755d]")
_CAPITAL_FIRST_TALENTED_WOMAN = re.compile(r"(?:\u4eac\u57ce|\u90fd\u57ce)\u7b2c\u4e00\u624d\u5973")

_BIOLOGICAL_CHILD_SOURCE = re.compile(r"\u4eb2\u751f|\u89aa\u751f")
_BIOLOGICAL_PARENT_SOURCE = re.compile(r"(?:\u4eb2\u751f|\u89aa\u751f)(?:\u7236\u4eb2|\u7236\u89aa|\u6bcd\u4eb2|\u6bcd\u89aa|\u7236\u6bcd)")
_ADOPTED_DAUGHTER_SOURCE = re.compile(r"(?<!\u5305)(?:\u517b\u5973|\u990a\u5973)")


def rhetorical_palace_knowledge_preserved(source: str, translated: str, *, target_language: str = "pt-BR") -> bool:
    """High-confidence equivalence, never a general exemption for 不."""
    if not str(target_language).casefold().startswith("pt"):
        return False
    if not _RHETORICAL_PALACE_KNOWING.search(str(source or "")):
        return False
    target = _fold(translated)
    if _TARGET_EXPLICIT_NEGATION.search(target):
        return False
    entered = bool(re.search(r"\b(?:entre|entrar|entra|entrou|entrando|entrara|ingresse|ingressar)\b", target))
    palace = bool(re.search(r"\bpalacio\b", target))
    future_knowledge = bool(re.search(
        r"\b(?:sabera|vai\s+saber|descobrira|vai\s+descobrir|ficara\s+sabendo|entendera|vai\s+entender)\b",
        target,
    ))
    return entered and palace and future_knowledge


def rhetorical_palace_semantic_override(
    source: str,
    translated: str,
    review: dict,
    *,
    target_language: str = "pt-BR",
) -> dict | None:
    """Accept only a fully evidenced, tone-only false negative for this construction."""
    if not str(target_language or "").casefold().startswith("pt"):
        return None
    if str(review.get("decision") or "").casefold() == "accepted":
        return None
    evidence_fields = ("source_facts", "candidate_facts", "omissions", "additions", "uncertainties")
    if any(not isinstance(review.get(key), list) for key in evidence_fields):
        return None
    if not review.get("source_facts") or not review.get("candidate_facts"):
        return None
    if any(review.get(key) for key in ("omissions", "additions", "uncertainties")):
        return None
    reason = _fold(str(review.get("reason") or ""))
    if not any(marker in reason for marker in ("retorica", "retorico", "rhetorical", "interrogative")):
        return None
    if any(marker in reason for marker in ("nao natural", "unnatural", "gramatical", "ungrammatical", "fluidez", "fluency")):
        return None
    if not str(translated or "").rstrip().endswith(("?", "？")):
        return None
    if not rhetorical_palace_knowledge_preserved(source, translated, target_language=target_language):
        return None
    accepted = dict(review)
    original_reason = str(review.get("reason") or "")[:240]
    accepted.update({
        "decision": "accepted",
        "reason": (
            "Excecao deterministica restrita para a pergunta retorica positiva 不就知道: "
            "o candidato preserva entrada no palacio e descoberta futura em forma interrogativa, "
            "sem negacao explicita; nao ha omissoes, acrescimos ou incertezas reportados. "
            "Motivo anterior do juiz: " + original_reason
        )[:600],
        "model": str(review.get("model") or "local")[:80] + "+deterministic_rhetorical_rule",
        "reviewer": "novelfinder_deterministic_semantic_rule",
    })
    return accepted


def _fold(text: str) -> str:
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", str(text or "").casefold())
        if not unicodedata.combining(character)
    )


def source_semantic_constraints(
    source: str,
    *,
    target_language: str = "pt-BR",
) -> list[str]:
    """Return narrow prompt hints only when the Chinese wording is explicit."""
    text = str(source or "")
    target_is_portuguese = str(target_language or "").strip().casefold().startswith("pt")
    constraints: list[str] = []
    if _RHETORICAL_PALACE_KNOWING.search(text):
        constraints.append(
            "rhetorical question 进宫不就知道: 不就知道 predicts positive future discovery after entering the palace; do not read it as a negative or a past entry. "
            "For a compact pt-BR subtitle, 'Entrando no palácio, saberá?' preserves the rhetorical question and positive future discovery; do not require literal 'não'. The vocative 侯爷 may be omitted only when timing is too short and context identifies the Marquis."
            if target_is_portuguese
            else "rhetorical question 进宫不就知道: 不就知道 predicts positive future discovery after entering the palace; do not read it as a negative or a past entry. A compact equivalent is 'Once you enter the palace, you will know?'; omit the Marquis vocative only when timing is too short and context identifies the addressee."
        )
    if _CAPITAL_FIRST_TALENTED_WOMAN.search(text):
        constraints.append(
            "construction \u4eac\u57ce\u7b2c\u4e00\u624d\u5973: preserve both the capital setting and the top-ranked female talent. "
            "In pt-BR, 'a mulher mais talentosa da capital' faithfully expresses both; do not report \u4eac\u57ce or \u7b2c\u4e00 as omitted when those target meanings are present."
            if target_is_portuguese
            else "construction \u4eac\u57ce\u7b2c\u4e00\u624d\u5973: preserve the capital setting and the top-ranked female talent, such as 'the capital's most talented woman'."
        )
    if "\u6211\u8eab\u4e0a\u8fd8\u6709" in text:
        constraints.append(
            'first_person_singular_possession: use "tenho" or "comigo"; never plural "temos"'
        )
    if re.search(r"\u62a5\u544a(?:\u76f8\u5173|\u6709\u5173|\u4e3b\u7ba1)?\u90e8\u95e8", text):
        constraints.append(
            "report_department_action: preserve the instruction to notify/report to the department; do not narrate it in the past"
        )
    if re.search(r"\u6d3e(?:\u4e13\u4e1a|\u6280\u672f)?(?:\u56e2\u961f|\u961f\u4f0d|\u4eba\u5458)", text):
        constraints.append(
            "dispatch_team_action: preserve the instruction to send a professional or technical team"
        )
    if "\u5e95\u724c" in text:
        constraints.append(
            'idiom: translate as "trunfo", "cartas escondidas" or an equivalent poker hand; never "cartas do fundo"'
        )
    if "\u4eba\u8bdd" in text:
        constraints.append(
            'idiom 人话: use "falar algo sensato/decente" or an equivalent idiomatic phrase; avoid literal "coisa humana/fala humana"'
        )
    if "\u70c2\u6ce5\u6276\u4e0d\u4e0a\u5899" in text:
        constraints.append(
            'idiom 烂泥扶不上墙: describe someone as a hopeless case or someone who cannot be helped; never translate the mud/wall literally'
        )
    if "\u4e00\u53a2\u60c5\u613f" in text:
        constraints.append(
            'idiom 一厢情愿: preserve "wishful thinking/one-sided wish"; do not reduce it to doing something "with will"'
        )
    if "\u706b\u70e7\u5230\u81ea\u5df1\u8eab\u4e0a" in text:
        constraints.append(
            'idiom 火烧到自己身上: preserve fear that trouble or blame will affect the speaker; do not describe literal fire'
        )
    if "\u843d\u4e2a\u79c1\u4f1a" in text:
        constraints.append(
            'idiom 落个私会: preserve the risk of being caught or rumored to meet secretly; do not translate as losing a private life'
        )
    if "\u5403\u51fa\u70b9\u8089" in text:
        constraints.append(
            'idiom 吃出点肉: describe finally gaining a little weight/flesh; do not translate 肉干 as dried meat'
        )
    if "\u767d\u83dc" in text:
        constraints.append(
            'term 白菜: use Chinese cabbage/napa cabbage or couve-chinesa/repolho chinês; preserve the vegetable and do not substitute another ingredient'
        )
    if "\u94c1\u9505\u7096" in text:
        constraints.append(
            'dish 铁锅炖: describe a stew cooked in an iron pot; never translate 铁锅 as a cook or as an iron-made dish'
        )
    if "\u9992\u5934" in text or "\u9762\u6761" in text:
        constraints.append(
            'food terms: 馒头 means steamed bun and 面条 means noodles; do not invent similar-sounding foods'
        )
    if "\u5730\u5951" in text:
        constraints.append(
            'term 地契: preserve that this is a land/property deed; a generic place or unrelated document is inaccurate'
        )
    if "\u5206\u5bb6" in text:
        constraints.append(
            'term 分家: preserve splitting into separate households/property; it does not mean getting married'
        )
    if "\u624e\u9a6c\u6b65" in text:
        constraints.append(
            'term 扎马步: translate as taking/holding a horse stance; it is a martial-arts stance, not meditation or a monkey step'
        )
    if "\u8fb9\u5173" in text:
        constraints.append(
            'historical term 边关: a military frontier/border garrison, not an edge or side'
        )
    if "\u9a7f\u7ad9" in text:
        constraints.append(
            'historical term 驿站: a relay/way station for travelers and messages, not an unrelated modern railway station'
        )
    if "\u8fde\u591c" in text:
        constraints.append(
            'temporal term 连夜: preserve doing/sending something through the night or without waiting until the next day'
        )
    if "\u5230\u4e86\u90a3\u513f" in text:
        constraints.append(
            'deixis 到了那儿: preserve arrival "there"; do not change the location to "here"'
        )
    if re.search(r"\u63a5(?:\u7684)?(?:\u5c31\u662f)?(?:\u4ed6|\u5979|\u60a8|\u4f60|\u4eba)", text):
        constraints.append(
            'action 接 + person: preserve going to fetch/pick up/receive that person; do not omit the action'
        )
    if "\u4faf\u5e9c" in text:
        constraints.append(
            'historical title 侯府: translate as the marquis household/residence (Casa/Mansão do Marquês); 侯 is marquis, not count, and Houfu is not a target-language title'
        )
    if _RHETORICAL_HOUFU_ECHO_SOURCE.search(text):
        constraints.append(
            "elliptical complaint 还有没有侯府 after 眼里还有没有我这个爹: ask whether she still cares about the marquis household, not how many separate marquis houses exist."
            if not target_is_portuguese
            else "reclamação elíptica 还有没有侯府 após 眼里还有没有我这个爹: pergunte se ela ainda se importa com a Casa do Marquês, não quantas casas de marquês existem."
        )
    if _MARQUIS_HOUSEHOLD_YOUNG_LADY_SOURCE.search(text):
        constraints.append(
            "侯府 title + young-woman term: preserve that 千金/小姐/姑娘/嫡女 refers to a young woman; do not turn her into a son."
            if not target_is_portuguese
            else "侯府 com 千金/小姐/姑娘/嫡女: preserve a referência a uma jovem; não transforme a personagem em filho/menino."
        )
    if "侯府" in text and "姑娘" in text:
        constraints.append(
            "侯府的姑娘: translate as young lady/young woman of the household; do not invent a biological daughter relationship unless the source states it."
            if not target_is_portuguese
            else "侯府的姑娘: traduza como jovem/moça da casa; não invente parentesco de filha biológica se o texto não o disser."
        )
    if _ADOPTED_DAUGHTER_SOURCE.search(text):
        constraints.append(
            "term 养女/養女: preserve adopted daughter, not a plain biological daughter."
            if not target_is_portuguese
            else "termo 养女/養女: preserve filha adotiva, não a reduza a filha sem indicar a adoção."
        )
    if "侯府" in text and _ADOPTED_DAUGHTER_SOURCE.search(text):
        constraints.append(
            "侯府养女: preserve both the adopted daughter relationship and the marquis household; do not turn the named daughter into the household's lord."
            if not target_is_portuguese
            else "侯府养女: preserve tanto a relação de filha adotiva quanto a Casa do Marquês; não transforme a filha citada em senhorio da casa."
        )
    if "大家闺秀" in text or "大家閨秀" in text:
        constraints.append(
            "term 大家闺秀/大家閨秀: a refined, well-bred young lady from a respectable family; it does not mean friendship."
            if not target_is_portuguese
            else "termo 大家闺秀/大家閨秀: jovem refinada e bem-educada de família respeitável; não significa amizade."
        )
    if "永定侯府" in text:
        constraints.append("proper household name 永定侯府: preserve Yongding; do not change it to Yongchang.")
    if "永昌侯府" in text:
        constraints.append("proper household name 永昌侯府: preserve Yongchang; do not change it to Yongding.")
    if "祠堂" in text:
        constraints.append(
            "cultural term 祠堂: use ancestral hall/family ancestral hall and preserve the stated movement/action; avoid a generic temple or shrine."
            if not target_is_portuguese
            else "termo cultural 祠堂: use salão ancestral e preserve o movimento/ação indicado; evite templo ou santuário genérico."
        )
    if _RELY_ON_MARQUIS_HOUSEHOLD_SOURCE.search(text):
        constraints.append(
            "causative pattern 靠侯府帮他当上皇帝: preserve that support from the marquis household helped him become Emperor; do not reduce it to sequence ('after the household')."
            if not target_is_portuguese
            else "construção 靠侯府帮他当上皇帝: preserve que o apoio da Casa do Marquês o ajudou a se tornar imperador; não reduza a uma sequência temporal ('depois da casa')."
        )
    if _ANCESTRAL_HALL_PENITENCE_SOURCE.search(text):
        constraints.append(
            "action pattern 出祠堂...磕头认错: preserve leaving the ancestral hall, kneeling/bowing, and admitting fault."
            if not target_is_portuguese
            else "construção 出祠堂...磕头认错: preserve sair do salão ancestral, ajoelhar-se/prostrar-se e admitir o erro."
        )
    if _FIVE_MEALS_NOT_NEW_SOURCE.search(text):
        constraints.append(
            "expression 一天吃五顿都不新鲜: means that eating five meals a day is no longer unusual/new; do not describe food as stale or not fresh."
            if not target_is_portuguese
            else "expressão 一天吃五顿都不新鲜: significa que fazer cinco refeições por dia já não é novidade; não diga que a comida ficou velha ou sem frescor."
        )
    if "往常" in text:
        constraints.append(
            "time term 往常: preserve the habitual sense ('usually/as usual'), not a single one-time event."
            if not target_is_portuguese
            else "termo temporal 往常: preserve o sentido habitual ('normalmente/de costume'), não transforme em um único evento."
        )
    if _JEALOUS_BY_NATURE_SOURCE.search(text):
        constraints.append(
            "expression 嫉妒成性/妒忌成性: preserve the explicit jealousy trait; do not omit it or replace it with an unrelated description."
            if not target_is_portuguese
            else "expressão 嫉妒成性/妒忌成性: preserve o traço explícito de inveja/ciúme; não o omita nem o troque por uma descrição sem relação."
        )
    if _EMPHATIC_IDENTITY_SOURCE.search(text) and not _EXPLICIT_BIRTH_ORDER_SOURCE.search(text):
        constraints.append(
            "construction 才是: preserve identity/contrast (who is the one); by itself it does not mean eldest/firstborn, so do not invent birth order absent explicit source wording."
            if not target_is_portuguese
            else "construção 才是: preserve a identidade/contraste (quem é); por si só não significa primogênita/mais velha. Não invente ordem de nascimento sem indicação explícita."
        )
    if _HISTORICAL_QIN_AND_PAINTING.search(text):
        constraints.append(
            "historical skill 琴: preserve the traditional Chinese string instrument; do not substitute violin/fiddle unless the source context explicitly identifies one."
            if not target_is_portuguese
            else "termo histórico 琴: preserve o instrumento tradicional chinês de cordas; não substitua por violino sem que o contexto-fonte o identifique explicitamente."
        )
    if _MARQUIS_SOURCE_TITLE.search(text):
        constraints.append(
            'historical rank 侯爷/本侯/侯爵: preserve the Marquis rank; never change it to Conde/Condessa/condado. 本侯 is the speaker referring to themself as the Marquis; do not invent a personal name.'
        )
    if _COURT_EUNUCH_ADDRESS.search(text):
        constraints.append(
            "court address 公公: preserve the eunuch/court attendant role; do not turn it into a family relationship."
            if not target_is_portuguese
            else "tratamento de corte 公公: preserve o cargo de eunuco/servidor da corte; não transforme em parentesco."
        )
    if _ELDER_MAID_TITLE.search(text):
        constraints.append(
            "household title 嬷嬷/嬤嬤: preserve the senior maid/nanny/governess role; do not call her a biological grandmother or generic lady."
            if not target_is_portuguese
            else "título doméstico 嬷嬷/嬤嬤: preserve a função de ama/governanta/criada mais velha; não chame de avó biológica ou senhora genérica."
        )
    if "\u965b\u4e0b" in text:
        constraints.append(
            "imperial form 陛下: preserve the formal His/Your Majesty address; do not reduce it to a generic king or literal 'Mr Emperor'."
            if not target_is_portuguese
            else "forma imperial 陛下: preserve o tratamento formal 'Sua/Vossa Majestade'; não reduza a rei nem traduza o título literalmente."
        )
    if _IMPERIAL_DAILY_AFFAIRS.search(text):
        constraints.append(
            "expression 陛下日理万机: preserve Sua Majestade's formal imperial title and daily care of many state affairs; do not reduce it to a generic statement that the king handles everything or invent waiting."
            if target_is_portuguese
            else "expression 陛下日理万机: preserve the Emperor's formal title and daily care of many state affairs; do not reduce it to a generic statement that the king handles everything or invent waiting."
        )
    if _REPLY_TO_MAJESTY.search(text):
        constraints.append(
            "formula 回陛下: preserve a respectful reply/report preface addressed to Your Majesty; 回 means replying, not physically returning."
            if not target_is_portuguese
            else "fórmula 回陛下: preserve a respectful response to Sua Majestade; significa responder, não retornar fisicamente ao imperador."
        )
    if _RIPENS_IN_SEVEN_DAYS.search(text):
        constraints.append(
            "expression 七天就熟: preserve that the crop ripens/matures in seven days; do not say it yields/is harvested in seven days."
            if not target_is_portuguese
            else "expressão 七天就熟: diga que a plantação amadurece em sete dias; não afirme que a colheita acontece em sete dias."
        )
    if _FAILURE_BECOMES_MARTYR.search(text):
        constraints.append(
            "idiom 不成功便成仁: preserve the idea of dying/martyrdom for a just cause if one fails; do not turn 仁 into merely being benevolent."
            if not target_is_portuguese
            else "expressão 不成功便成仁: preserve que, se falhar, morrerá/sacrificará a vida por uma causa; não transforme 仁 em apenas 'ser benevolente'."
        )
    if _PLANTING_CAPACITY_LIMIT.search(text):
        constraints.append(
            "expression 再多也种不过来: preserve that even more planting/work cannot all be completed; do not replace planting with weight, cargo, or a vehicle."
            if not target_is_portuguese
            else "expressão 再多也种不过来: preserve que, mesmo com mais, não será possível plantar tudo; não troque plantio por peso, carga ou carroça."
        )
    if _CHINESE_MASS_UNIT.search(text):
        constraints.append(
            "Chinese unit 斤 is a mass unit: preserve it as jin in the target; never substitute li, pounds, pings, or the area unit mu."
            if not target_is_portuguese
            else "unidade chinesa 斤 é massa: preserve como jin; não substitua por li, libras, pings nem pela unidade de área mu."
        )
    if _CHINESE_LAND_UNIT.search(text):
        constraints.append(
            "Chinese unit 亩/畝 is land area: preserve it as mu; do not turn it into weight, cargo, or a vehicle."
            if not target_is_portuguese
            else "unidade chinesa 亩/畝 mede área de terra: preserve como mu; não transforme em peso, carga ou veículo."
        )
    if _LITERATI_SOURCE.search(text):
        constraints.append(
            "term 书生/書生 means a scholar/student/man of letters, not books or a bookstore."
            if not target_is_portuguese
            else "termo 书生/書生 significa estudante/letrado, não livros nem livraria."
        )
    if _ISOLATED_HA.fullmatch(text):
        constraints.append(
            "interjection 哈: preserve a laugh/exclamation; do not translate it as the Portuguese verb haver."
            if target_is_portuguese
            else "interjection 哈: preserve it as a laugh/exclamation; do not translate it as an existential verb."
        )
    if _WAIVE_FORMALITIES.search(text):
        constraints.append(
            "expression 免了免了 in response to a bow/greeting: preserve the polite waiver of formalities; do not translate it as 'always'."
            if not target_is_portuguese
            else "expressão 免了免了 ao responder a uma reverência/saudação: dispense a formalidade com clareza, como 'Não precisa'; não traduza como 'sempre' nem use uma resposta ambígua."
        )
    if _TRUE_ENOUGH.search(text):
        constraints.append(
            "expression 真够了/真夠了: preserve that something is enough or has reached its limit; do not turn it into praise of quality."
            if not target_is_portuguese
            else "expressão 真够了/真夠了: preserve 'já chega/é o bastante'; não transforme em elogio de sabor ou qualidade."
        )
    if ("\u59d1\u5a18" in text or "\u5c0f\u59d0" in text) and not _YOUNG_LADY_REASSURE.search(text):
        constraints.append(
            "form of address 小姐/姑娘: preserve the young-lady/Miss sense; do not change it to Mrs./older lady or invent kinship."
            if not target_is_portuguese
            else "forma de tratamento 小姐/姑娘: preserve o sentido de jovem senhorita; não troque por Senhora/Sra. nem invente parentesco."
        )
    if "\u5927\u5c0f\u59d0" in text:
        constraints.append(
            "household rank 大小姐: preserve the eldest/first young-lady title; do not literalize it as a big house or first lady."
            if not target_is_portuguese
            else "título familiar 大小姐: preserve a senhorita mais velha/primogênita; não traduza literalmente como casa grande ou primeira senhora."
        )
    if "\u4e8c\u5c0f\u59d0" in text:
        constraints.append(
            "household rank 二小姐: preserve that she is the second young miss/daughter in the family."
            if not target_is_portuguese
            else "título familiar 二小姐: preserve que ela é a segunda senhorita/segunda filha da família."
        )
    if "\u695a\u695a\u59d1\u5a18" in text:
        constraints.append(
            "proper name 楚楚姑娘: preserve the full name Chuchu and a young-lady form of address; do not shorten it to Chu or invent the surname Song."
        )
    if _YOUNG_LADY_REASSURE.search(text):
        constraints.append(
            "form of address 姑娘放心: address a young woman respectfully as Miss/young lady; do not imply a daughter or family relationship."
            if not target_is_portuguese
            else "forma de tratamento 姑娘放心: trate a interlocutora com respeito como Senhorita/Moça; evite Senhora/Sra. e não invente parentesco de filha."
        )
    if any(term in text for term in ("\u5e72\u7239", "\u4e7e\u7239")):
        constraints.append(
            "kinship 干爹/乾爹: preserve the non-legal godfather relationship as padrinho; do not turn it into legal adoption or a literal spiritual father."
            if target_is_portuguese
            else "kinship 干爹/乾爹: preserve the non-legal godfather relationship; do not turn it into legal adoption or a literal spiritual father."
        )
    if any(term in text for term in ("\u5e72\u5a18", "\u4e7e\u5a18")):
        constraints.append(
            "kinship 干娘/乾娘: preserve the non-legal godmother relationship as madrinha; do not translate it as an adoptive, biological, or in-law mother."
            if target_is_portuguese
            else "kinship 干娘/乾娘: preserve the non-legal godmother relationship; do not imply legal adoption or a biological/in-law mother."
        )
    if any(term in text for term in ("\u5e72\u5973\u513f", "\u5e72\u5973\u5152", "\u4e7e\u5973\u513f", "\u4e7e\u5973\u5152")):
        constraints.append(
            "kinship 干女儿/干女兒: preserve the goddaughter relationship as afilhada; do not imply legal adoption."
            if target_is_portuguese
            else "kinship 干女儿/干女兒: preserve the goddaughter relationship; do not imply legal adoption."
        )
    if any(term in text for term in ("\u5e72\u513f\u5b50", "\u5e72\u5152\u5b50", "\u4e7e\u513f\u5b50", "\u4e7e\u5152\u5b50")):
        constraints.append(
            "kinship 干儿子/干兒子: preserve the godson relationship as afilhado; do not imply legal adoption."
            if target_is_portuguese
            else "kinship 干儿子/干兒子: preserve the godson relationship; do not imply legal adoption."
        )
    if _BIOLOGICAL_CHILD_SOURCE.search(text):
        constraints.append(
            "parentesco de filho biológico: preserve a relação explícita de filiação biológica; em pt-BR use 'filho/filha biológico(a)' ou 'filho/filha de sangue', não enfraqueça para 'filho(a) que você realmente tem' ou 'filho(a) de verdade'."
            if target_is_portuguese
            else "kinship biological-child relationship: preserve the explicit biological parent-child relationship; use biological child/son/daughter or an explicit blood relationship, not a generic 'real/true child'."
        )
    older_sister_present = any(term in text for term in ("\u59d0\u59d0", "\u59ca\u59ca"))
    older_brother_present = "\u54e5\u54e5" in text
    if target_is_portuguese and older_sister_present and older_brother_present:
        constraints.append(
            "kinship sibling age: both an older sister and older brother are explicit; 'irmãos mais velhos' is an acceptable concise collective translation that preserves both."
        )
    sibling_terms = (
        (("\u59d0\u59d0", "\u59ca\u59ca"), "older sister", "irmã mais velha"),
        (("\u54e5\u54e5",), "older brother", "irmão mais velho"),
        (("\u59b9\u59b9",), "younger sister", "irmã mais nova"),
        (("\u5f1f\u5f1f",), "younger brother", "irmão mais novo"),
    )
    for source_terms, relation, portuguese_relation in sibling_terms:
        if target_is_portuguese and older_sister_present and older_brother_present and relation in {"older sister", "older brother"}:
            continue
        if any(term in text for term in source_terms):
            translated_relation = f"preserve {portuguese_relation}" if target_is_portuguese else f"preserve the {relation} relation"
            constraints.append(
                f"kinship sibling age: {relation} is explicit in the source; {translated_relation}, and do not reduce it to a generic sibling."
            )
    if "\u6ee1\u95e8" in text:
        constraints.append(
            'scope 满门: refer to the entire family/household, not only the physical house'
        )
    if "\u5ae1\u5973" in text:
        constraints.append(
            'historical status 嫡女: preserve legitimate daughter/daughter of the principal wife; do not infer eldest/firstborn unless stated'
        )
    if "\u7cae\u8349" in text:
        constraints.append(
            'historical term 粮草: military grain and forage/provisions, not fruit'
        )
    return constraints


def semantic_fidelity_issues(
    source: str,
    translated: str,
    *,
    target_language: str = "pt-BR",
) -> list[str]:
    """Return conservative target-language warnings for source-grounded semantic errors."""
    language = str(target_language or "").strip().casefold()
    target_is_portuguese = language.startswith("pt")
    target_is_english = language.startswith("en")
    if not (target_is_portuguese or target_is_english):
        return []
    source_text = str(source or "")
    target = _fold(translated)
    issues: list[str] = []
    if (
        _EMPHATIC_IDENTITY_SOURCE.search(source_text)
        and not _EXPLICIT_BIRTH_ORDER_SOURCE.search(source_text)
        and _FALSE_BIRTH_ORDER_TARGET.search(target)
    ):
        issues.append("fidelidade_semantica_status (才是 enfatiza identidade; não significa primogênita/eldest)")
    if _HISTORICAL_QIN_AND_PAINTING.search(source_text) and _WRONG_QIN_INSTRUMENT_TARGET.search(target):
        issues.append("fidelidade_semantica_instrumento (琴 em contexto histórico não equivale automaticamente a violino)")
    if _MARQUIS_HOUSEHOLD_YOUNG_LADY_SOURCE.search(source_text) and re.search(
        r"\b(?:filh[oa]s?|meninos?|son|sons|boy|boys)\b", target
    ) and not re.search(
        r"\b(?:(?:a|as|uma|umas)\s+jovens?|senhorit\w*|dam\w*|mulher\w*|filhas?|herdeira|young\s+lad(?:y|ies)|young\s+woman|daughter\w*|heiress|female)\b",
        target,
    ):
        issues.append("fidelidade_semantica_genero (侯府 jovem senhora traduzida como personagem masculina)")
    if _MARQUIS_HEIRESS_SOURCE.search(source_text):
        has_legitimate_status = bool(re.search(
            r"\b(?:legitim\w*|da\s+esposa\s+principal|principal\s+wife|rightful)\b", target
        ))
        has_daughter_or_heiress = bool(re.search(
            r"\b(?:filh[oa]s?|herdeir[oa]s?|daughter\w*|heiress|female\s+heir)\b", target
        ))
        if not (has_legitimate_status and has_daughter_or_heiress):
            issues.append("fidelidade_semantica_status (嫡女 exige filha legítima/herdeira legítima)")
    if _JEALOUS_BY_NATURE_SOURCE.search(source_text) and not re.search(
        r"\b(?:invej\w*|ciument\w*|jealous\w*)\b", target
    ):
        issues.append("fidelidade_semantica_traco (嫉妒成性 exige preservar inveja/ciúme)")
    if _ELDEST_YOUNG_LADY_SOURCE.search(source_text) and not re.search(
        r"\b(?:senhorit[ao]s?|miss(?:es)?|filh[oa]s?\s+mais\s+velh[oa]s?|senhorit[ao]s?\s+mais\s+velh[ao]s?|primogenit[oa]s?|mais\s+velh[oa]s?|eldest|oldest|first\s+(?:young\s+)?(?:miss|lady)|first\s+daughter)\b",
        target,
    ):
        issues.append("fidelidade_semantica_status (大小姐 exige preservar o título de jovem senhora mais velha)")
    if _RELY_ON_MARQUIS_HOUSEHOLD_SOURCE.search(source_text) and not re.search(
        r"\b(?:apoio|ajuda|auxilio|gracas\s+a|support|help|assistance|aid)\b", target
    ):
        issues.append("fidelidade_semantica_causal (靠侯府帮他当上皇帝 exige apoio causal da Casa do Marquês)")
    if "祠堂" in source_text and re.search(r"\b(?:santuario|templo|shrine|sanctuary)\b", target) and not re.search(
        r"\b(?:ancestral|ancestrais|antepassados)\b", target
    ):
        issues.append("fidelidade_semantica_referencia_cultural (祠堂 reduzido a templo/santuário genérico)")
    if _ANCESTRAL_HALL_PENITENCE_SOURCE.search(source_text):
        has_kneeling_or_bowing = bool(re.search(
            r"\b(?:ajoelh\w*|prostr\w*|curv\w*|kowtow|kneel\w*|bow\w*)\b", target
        ))
        has_admitting_fault = bool(re.search(
            r"\b(?:admit\w*|confess\w*|reconhec\w*|assum\w*\s+(?:o\s+)?erro|wrongdoing|fault|culpa)\b",
            target,
        ))
        if not (has_kneeling_or_bowing and has_admitting_fault):
            issues.append("fidelidade_semantica_acao (磕头认错 exige prostrar-se e admitir o erro)")
    if _FIVE_MEALS_NOT_NEW_SOURCE.search(source_text) and re.search(
        r"\b(?:nao\s+(?:fica\s+)?fresc[oa]s?|not\s+(?:be\s+)?fresh)\b", target
    ):
        issues.append("fidelidade_semantica_idioma (不新鲜 neste contexto significa não ser novidade)")
    if "往常" in source_text and not re.search(
        r"\b(?:normalmente|geralmente|costumav\w*|de\s+costume|habitual|usual|as\s+usual|usually|normally|typically)\b",
        target,
    ):
        issues.append("fidelidade_semantica_tempo (往常 exige sentido habitual)")
    if "侯府" in source_text and "姑娘" in source_text and re.search(
        r"\b(?:filh[oa]s?|daughter\w*)\b", target
    ):
        issues.append("fidelidade_semantica_parentesco (姑娘 não autoriza inventar relação de filha)")
    if _ADOPTED_DAUGHTER_SOURCE.search(source_text):
        if not re.search(r"\b(?:filha\s+adotiva|adopted\s+daughter)\b", target):
            issues.append("fidelidade_semantica_parentesco (养女 exige preservar filha adotiva)")
    if "侯府" in source_text and _ADOPTED_DAUGHTER_SOURCE.search(source_text) and not re.search(
        r"\b(?:marques|marquis)\b", target
    ):
        issues.append("fidelidade_semantica_titulo (侯府养女 exige preservar a Casa do Marquês)")
    if "大家闺秀" in source_text or "大家閨秀" in source_text:
        if re.search(r"\b(?:amizade|friendship|friends?)\b", target):
            issues.append("fidelidade_semantica_termo (大家闺秀 significa jovem de boa família, não amizade)")
    if "侯府" in source_text and "hui" not in source_text and re.search(
        r"\b(?:casa|mansao|familia)\s+de\s+hui\b|\b(?:house|manor|household)\s+of\s+hui\b|\bhui['’]s\s+(?:house|manor|household)\b",
        target,
    ):
        issues.append("fidelidade_semantica_entidade (侯府 não autoriza inventar a Casa de Hui)")
    if "永定侯府" in source_text and re.search(r"\byongchang\b", target):
        issues.append("fidelidade_semantica_entidade (永定侯府 não é a Casa do Marquês de Yongchang)")
    if "永昌侯府" in source_text and re.search(r"\byongding\b", target):
        issues.append("fidelidade_semantica_entidade (永昌侯府 não é a Casa do Marquês de Yongding)")
    if _RHETORICAL_HOUFU_ECHO_SOURCE.search(source_text) and _MULTIPLE_HOUFU_TARGET.search(target):
        issues.append("fidelidade_semantica_forca_retórica (侯府 aqui é uma cobrança sobre a Casa do Marquês, não uma contagem de casas)")
    if "\u4faf\u5e9c" in source_text and _HOUFU_WRONG_TARGET.search(target):
        issues.append(
            "fidelidade_semantica_titulo (侯府 traduzido com título incorreto ou mantido como Hou/Houfu)"
        )
    if _BIOLOGICAL_CHILD_SOURCE.search(source_text):
        parent_source = _BIOLOGICAL_PARENT_SOURCE.search(source_text)
        if target_is_portuguese:
            if parent_source:
                source_parent = parent_source.group(0)
                if re.search(r"\u7236\u6bcd", source_parent):
                    has_child_relation = bool(re.search(r"\bpais\b", target))
                elif re.search(r"(?:\u7236\u4eb2|\u7236\u89aa)", source_parent):
                    has_child_relation = bool(re.search(r"\bpai\b", target))
                elif re.search(r"(?:\u6bcd\u4eb2|\u6bcd\u89aa)", source_parent):
                    has_child_relation = bool(re.search(r"\bm[aã]e\b", target))
                else:
                    has_child_relation = bool(re.search(r"\bpais\b", target))
            else:
                has_child_relation = bool(re.search(r"\b(?:filh[oa]s?|criancas?|descendentes?)\b", target))
            has_biological_marker = bool(
                re.search(r"\bbiologic[oa]s?\b|\bde\s+(?:(?:meu|minha|seu|sua|proprio|propria)\s+)?sangue\b", target)
            )
        else:
            if parent_source:
                source_parent = parent_source.group(0)
                role = "parents" if "\u7236\u6bcd" in source_parent else (
                    "father" if re.search(r"(?:\u7236\u4eb2|\u7236\u89aa)", source_parent) else "mother"
                )
                has_child_relation = bool(re.search(rf"\b{role}\b", target))
            else:
                has_child_relation = bool(re.search(r"\b(?:child|children|son|daughter|kid|kids|offspring)\b", target)) or bool(
                    re.search(r"\b(?:own|your|my)\s+flesh\s+and\s+blood\b", target)
                )
            has_biological_marker = bool(
                re.search(r"\bbiological\b|\bblood[- ]related\b|\bflesh\s+and\s+blood\b", target)
            )
        if not (has_child_relation and has_biological_marker):
            issues.append(
                "fidelidade_semantica_parentesco_biologico (亲生 exige parentesco explícito e vínculo biológico/de sangue)"
            )
    if not target_is_portuguese:
        return issues
    if _CAPITAL_FIRST_TALENTED_WOMAN.search(source_text):
        has_capital = bool(re.search(r"\bcapital\b", target))
        has_top_female_talent = bool(re.search(
            r"\b(?:mulher|dama)\s+mais\s+talentosa\b"
            r"|\b(?:primeira|numero\s+(?:um|1))\b.{0,35}\b(?:mulher|dama|talentosa)\b"
            r"|\bmelhor\b.{0,30}\b(?:mulher|dama|talentosa)\b",
            target,
        ))
        if not has_capital:
            issues.append("fidelidade_semantica_local (京城 da 京城第一才女 omitido)")
        if not has_top_female_talent:
            issues.append("fidelidade_semantica_rank (第一才女 exige preservar a mulher mais talentosa/primeira da capital)")
    if _RHETORICAL_PALACE_KNOWING.search(source_text) and not rhetorical_palace_knowledge_preserved(
        source_text, translated, target_language=target_language
    ):
        issues.append("fidelidade_semantica_retórica (entrada no palácio e descoberta)")
    if "\u6211\u8eab\u4e0a\u8fd8\u6709" in source_text and not re.search(r"\b(?:tenho|comigo)\b", target):
        issues.append("fidelidade_semantica_pessoa (primeira pessoa singular ausente)")
    if re.search(r"\u62a5\u544a(?:\u76f8\u5173|\u6709\u5173|\u4e3b\u7ba1)?\u90e8\u95e8", source_text):
        if not re.search(r"\b(?:avis(?:e|ar)|inform(?:e|ar)|comuniqu(?:e|ar)|relat(?:e|ar))\b", target):
            issues.append("fidelidade_semantica_acao (aviso ao departamento ausente)")
    if re.search(r"\u6d3e(?:\u4e13\u4e1a|\u6280\u672f)?(?:\u56e2\u961f|\u961f\u4f0d|\u4eba\u5458)", source_text):
        if not re.search(r"\b(?:envi(?:e|ar)|mand(?:e|ar)|despach(?:e|ar))\b", target):
            issues.append("fidelidade_semantica_acao (envio da equipe ausente)")
    if "\u5e95\u724c" in source_text:
        idiom_ok = bool(
            re.search(r"\btrunfos?\b", target)
            or re.search(r"\bcartas?\s+(?:ocultas?|escondidas?)\b", target)
            or re.search(r"\bmao\s+(?:dele|dela)\b", target)
        )
        if not idiom_ok or re.search(r"\bcartas?\s+do\s+fundo\b", target):
            issues.append("fidelidade_semantica_idioma (bottom_card)")
    if "\u4eba\u8bdd" in source_text and re.search(
        r"\b(?:coisa humana|fala humana|palavras humanas)\b", target
    ):
        issues.append("fidelidade_semantica_idioma (expressao renhua literal)")
    if "\u70c2\u6ce5\u6276\u4e0d\u4e0a\u5899" in source_text and re.search(
        r"\b(?:lama|barro|parede|muro|arrastar)\b", target
    ):
        issues.append("fidelidade_semantica_idioma (metafora da lama literalizada)")
    if "\u4e00\u53a2\u60c5\u613f" in source_text and re.search(r"\bcom vontade\b", target):
        issues.append("fidelidade_semantica_idioma (desejo unilateral literalizado)")
    if "\u706b\u70e7\u5230\u81ea\u5df1\u8eab\u4e0a" in source_text and re.search(
        r"\b(?:fogo|queim\w*)\b", target
    ):
        issues.append("fidelidade_semantica_idioma (risco pessoal traduzido como fogo literal)")
    if "\u843d\u4e2a\u79c1\u4f1a" in source_text and re.search(
        r"\bvida\s+(?:privada|particular)\b", target
    ):
        issues.append("fidelidade_semantica_idioma (私会 confundido com vida privada)")
    if "\u5403\u51fa\u70b9\u8089" in source_text and re.search(
        r"\bcarne\s+(?:seca|desidratada|salgada)\b", target
    ):
        issues.append("fidelidade_semantica_idioma (肉干 interpretado como carne seca)")
    if "\u767d\u83dc" in source_text and re.search(
        r"\b(?:couve[\s-]*(?:flor|brasela|bruxelas|brasileira)|cenoura|alface|batata|enxofre)\b",
        target,
    ):
        issues.append("fidelidade_semantica_termo (白菜 substituida por outro ingrediente)")
    if "\u94c1\u9505\u7096" in source_text and re.search(
        r"\b(?:cozinheiro\s+de\s+ferro|chouri\s+de\s+ferro|ferro-grelha|chapa\s+de\s+ferro|cozido\s+de\s+ferro)\b",
        target,
    ):
        issues.append("fidelidade_semantica_prato (铁锅炖 literalizado)")
    if "\u9992\u5934" in source_text and re.search(r"\bmantinho\b", target):
        issues.append("fidelidade_semantica_alimento (馒头 confundido com mantinho)")
    if "\u5730\u5951" in source_text and not re.search(
        r"\b(?:escritura|documento|papel|titulo|terreno|imovel|propriedade|matricula|posse|deed)\b",
        target,
    ):
        issues.append("fidelidade_semantica_documento (地契 sem referencia a escritura/propriedade)")
    if "\u5206\u5bb6" in source_text and re.search(
        r"\b(?:casar|casamento|matrimonio|noivo|noiva|nupcias)\b", target
    ):
        issues.append("fidelidade_semantica_termo (分家 confundido com casamento)")
    if "\u624e\u9a6c\u6b65" in source_text and re.search(
        r"\b(?:meditacao|yoga|macaco|macaca|postura\s+de\s+oracao)\b", target
    ):
        issues.append("fidelidade_semantica_termo (扎马步 confundido com meditacao/macaco)")
    if "\u8fb9\u5173" in source_text and re.search(
        r"\b(?:borda|beirada|limite|fronteiras\s+da\s+fronteira)\b", target
    ):
        issues.append("fidelidade_semantica_local (边关 literalizado como borda)")
    if "\u9a7f\u7ad9" in source_text and re.search(r"\bestacao\b", target) and not re.search(
        r"\b(?:posto|parada|correio|revezamento|relay)\b", target
    ):
        issues.append("fidelidade_semantica_local (驿站 reduzido a estacao generica)")
    if "\u8fde\u591c" in source_text and re.search(r"\b(?:a noite|na noite|naquela noite)\b", target) and not re.search(
        r"\b(?:durante|toda|sem demora|sem esperar|imediatamente|madrugada|na mesma noite)\b",
        target,
    ):
        issues.append("fidelidade_semantica_tempo (连夜 sem ideia de urgencia/overnight)")
    if "\u5230\u4e86\u90a3\u513f" in source_text and re.search(r"\baqui\b", target) and not re.search(
        r"\b(?:la|ali|naquele lugar)\b", target
    ):
        issues.append("fidelidade_semantica_deixis (那儿 traduzido como aqui)")
    if re.search(r"\u63a5(?:\u7684)?(?:\u5c31\u662f)?(?:\u4ed6|\u5979|\u60a8|\u4f60|\u4eba)", source_text) and not re.search(
        r"\b(?:busc\w*|peg\w*|apanh\w*|receb\w*|traz\w*|trag\w*|lev\w*)\b", target
    ):
        issues.append("fidelidade_semantica_acao (busca/recebimento de pessoa omitido)")
    if (
        _MARQUIS_SOURCE_TITLE.search(source_text)
        and not re.search(r"\bmarques\b", target)
        and not rhetorical_palace_knowledge_preserved(
            source_text, translated, target_language=target_language
        )
    ):
        issues.append("fidelidade_semantica_titulo (侯 exige preservar o título de marquês)")
    if _MARQUIS_SOURCE_TITLE.search(source_text) and re.search(
        r"\b(?:conde|condessa|condado|count|earl)\b", target
    ):
        issues.append("fidelidade_semantica_titulo (侯 traduzido como conde/condado)")
    if _COURT_EUNUCH_ADDRESS.search(source_text) and not re.search(r"\beunuco\b", target):
        issues.append("fidelidade_semantica_titulo (公公 em contexto de corte deve manter o cargo de eunuco)")
    if _ELDER_MAID_TITLE.search(source_text) and not re.search(r"\b(?:amas?|governantas?|babas?|criad[ao]s?)\b", target):
        issues.append("fidelidade_semantica_titulo (嬷嬷 deve manter a função de ama/governanta/criada)")
    if "\u965b\u4e0b" in source_text and not re.search(
        r"\bmajestade\b|\bmaj\.(?=\s|$|[,;:!?])", target,
    ):
        issues.append("fidelidade_semantica_titulo (陛下 deve preservar Sua/Vossa Majestade)")
    if _IMPERIAL_DAILY_AFFAIRS.search(source_text):
        has_imperial_title = bool(re.search(
            r"\b(?:sua\s+)?majestade\b|\bmaj\.(?=\s|$|[,;:!?])", target,
        ))
        has_daily_care = bool(re.search(
            r"\b(?:diariamente|todos\s+os\s+dias|a\s+cada\s+dia|dia\s+apos\s+dia|constantemente|sem\s+parar|o\s+dia\s+inteiro|atarefad[oa])\b",
            target,
        ))
        has_many_affairs = bool(
            (
                re.search(r"\b(?:muitos?|muitas|inumeros?|inumeras|incontaveis|varios?|varias|sem\s+fim)\b", target)
                and re.search(r"\b(?:assuntos?|negocios?|tarefas?|questoes?|responsabilidades|deveres|afazeres|obrigacoes)\b", target)
            )
            or re.search(r"\batarefad[oa]\b", target)
        )
        if not (has_imperial_title and has_daily_care and has_many_affairs):
            issues.append("fidelidade_semantica_expressao (陛下日理万机: título e muitos assuntos diários)")
    if _REPLY_TO_MAJESTY.search(source_text) and re.search(r"\b(?:retorno|retorn\w*|volt\w*)\b", target):
        issues.append("fidelidade_semantica_perspectiva (回陛下 traduzido como deslocamento físico)")
    if _RIPENS_IN_SEVEN_DAYS.search(source_text):
        has_ripening = bool(re.search(r"\b(?:amadurec\w*|madur\w*|matur\w*|no\s+ponto)\b", target))
        has_time = bool(re.search(r"\b(?:sete|7)\s+dias\b|\buma\s+semana\b", target))
        if not (has_ripening and has_time):
            issues.append("fidelidade_semantica_tempo (七天就熟 exige amadurecer em sete dias, nao colher)")
    if _FAILURE_BECOMES_MARTYR.search(source_text) and not re.search(
        r"\b(?:morr\w*|mort\w*|martir\w*|sacrific\w*)\b", target
    ):
        issues.append("fidelidade_semantica_idioma (不成功便成仁 transformado em benevolência sem morte/sacrifício)")
    if _PLANTING_CAPACITY_LIMIT.search(source_text):
        has_planting = bool(re.search(r"\b(?:plant\w*|cultiv\w*|seme\w*)\b", target))
        has_limit = bool(re.search(
            r"\b(?:nao|impossivel|incapaz|sem\s+conseguir|nao\s+(?:da|consig\w*|pod\w*|tem\s+como))\b",
            target,
        ))
        if not (has_planting and has_limit):
            issues.append("fidelidade_semantica_acao (再多也种不过来: limite de plantio/capacidade omitido)")
    if _CHINESE_MASS_UNIT.search(source_text) and not re.search(r"\bjin(?:s)?\b", target):
        issues.append("fidelidade_semantica_unidade (斤 é massa e deve ser preservada como jin)")
    if _CHINESE_LAND_UNIT.search(source_text) and not re.search(r"\bmu(?:s)?\b", target):
        issues.append("fidelidade_semantica_unidade (亩/畝 é área e deve ser preservada como mu)")
    if _LITERATI_SOURCE.search(source_text):
        has_literati = bool(re.search(r"\b(?:estudant\w*|alun\w*|letrad\w*|estudios\w*|erudit\w*)\b", target))
        literal_books = bool(re.search(r"\b(?:livros?|livrarias?|books?|bookstores?)\b", target))
        if literal_books or not has_literati:
            issues.append("fidelidade_semantica_termo (书生/書生 é pessoa letrada, não livro/livraria)")
    if _ISOLATED_HA.fullmatch(source_text) and re.search(r"\bhá\b", str(translated or ""), re.IGNORECASE):
        issues.append("fidelidade_semantica_interjeicao (哈 traduzido como o verbo haver)")
    if _WAIVE_FORMALITIES.search(source_text):
        waiver = bool(re.search(
            r"\b(?:nao\s+(?:e\s+)?precis\w*|nao\s+ha\s+necessidade|sem\s+necessidade|dispens\w*|sem\s+cerimonias?|nada\s+de\s+cerimonias?|nao\s+faca\s+cerimonia|pode\s+(?:se\s+)?levant\w*|levant\w*[-\s]?se)\b",
            target,
        ))
        if not waiver:
            issues.append("fidelidade_semantica_forma_de_tratamento (免了免了 sem dispensa da reverência/formalidade)")
    if _TRUE_ENOUGH.search(source_text):
        praise = bool(re.search(
            r"\b(?:bom|boa|bons|boas|otimo|otima|excelente|delicioso|deliciosa|gostoso|gostosa|saboroso|saborosa|maravilhoso|maravilhosa)\b",
            target,
        ))
        enough = bool(re.search(
            r"\b(?:chega|basta|suficiente|bastante|ja\s+deu|nao\s+(?:preciso|quero)\s+mais|esta\s+bom|ta\s+bom)\b",
            target,
        ))
        if praise and not enough:
            issues.append("fidelidade_semantica_ato_de_fala (真够了 traduzido como elogio em vez de suficiência)")
    if (
        ("\u59d1\u5a18" in source_text or "\u5c0f\u59d0" in source_text)
        and not any(term in source_text for term in ("\u592b\u4eba", "\u592a\u592a"))
        and re.search(r"\b(?:senhora|sra|mrs|miss(?:is)?)\b", target)
    ):
        issues.append("fidelidade_semantica_forma_de_tratamento (姑娘 traduzido como senhora/Miss)")
    if _YOUNG_LADY_REASSURE.search(source_text) and re.search(r"\b(?:filh[oa]s?|paica)\b", target):
        issues.append("fidelidade_semantica_forma_de_tratamento (姑娘 traduzido como filha ou forma corrompida)")
    if "\u695a\u695a\u59d1\u5a18" in source_text:
        if not re.search(r"\bchu[\s-]*chu\b", target):
            issues.append("fidelidade_semantica_entidade (楚楚 nome Chuchu truncado/omitido)")
        if re.search(r"\bsong\b", target):
            issues.append("fidelidade_semantica_entidade (sobrenome Song inventado para 楚楚)")
    if "\u4e8c\u5c0f\u59d0" in source_text and not re.search(r"\b(?:segunda|2[ªa])\b", target):
        issues.append("fidelidade_semantica_status (二小姐 perdeu a posicao de segunda filha)")
    if any(term in source_text for term in ("\u5e72\u5a18", "\u4e7e\u5a18")) and not re.search(
        r"\b(?:madrinh|padrinh)as?\b", target
    ):
        issues.append("fidelidade_semantica_parentesco (干娘/乾娘 deve ser madrinha)")
    if any(term in source_text for term in ("\u5e72\u7239", "\u4e7e\u7239")) and not re.search(
        r"\bpadrinh[oa]s?\b", target
    ):
        issues.append("fidelidade_semantica_parentesco (干爹/乾爹 deve ser padrinho)")
    if any(term in source_text for term in ("\u5e72\u5973\u513f", "\u5e72\u5973\u5152", "\u4e7e\u5973\u513f", "\u4e7e\u5973\u5152")) and not re.search(
        r"\bafilhadas?\b", target
    ):
        issues.append("fidelidade_semantica_parentesco (干女儿/干女兒 deve ser afilhada)")
    if any(term in source_text for term in ("\u5e72\u513f\u5b50", "\u5e72\u5152\u5b50", "\u4e7e\u513f\u5b50", "\u4e7e\u5152\u5b50")) and not re.search(
        r"\bafilhados?\b", target
    ):
        issues.append("fidelidade_semantica_parentesco (干儿子/干兒子 deve ser afilhado)")
    sibling_requirements = (
        (("\u59d0\u59d0", "\u59ca\u59ca"), r"\b(?:irmas?|manas?)\s+mais\s+velhas?\b", "姐姐/姊姊 mais velha"),
        (("\u54e5\u54e5",), r"\b(?:irmao|mano)\s+mais\s+velho\b", "哥哥 mais velho"),
        (("\u59b9\u59b9",), r"\b(?:irmas?|manas?)\s+mais\s+novas?\b|\b(?:irma|mana)zinha\b|\bcacula\b", "妹妹 mais nova"),
        (("\u5f1f\u5f1f",), r"\b(?:irmao|mano)\s+mais\s+novo\b", "弟弟 mais novo"),
    )
    older_siblings_translated_collectively = (
        any(term in source_text for term in ("\u59d0\u59d0", "\u59ca\u59ca"))
        and "\u54e5\u54e5" in source_text
        and re.search(r"\birmaos\s+mais\s+velhos\b", target)
    )
    for source_terms, translated_pattern, label in sibling_requirements:
        if older_siblings_translated_collectively and label in {"姐姐/姊姊 mais velha", "哥哥 mais velho"}:
            continue
        if any(term in source_text for term in source_terms) and not re.search(translated_pattern, target):
            issues.append(f"fidelidade_semantica_parentesco ({label} omitido)")
    if "\u6ee1\u95e8" in source_text and re.search(
        r"\btoda\s+(?:a\s+)?casa\b", target
    ) and not re.search(r"\b(?:familia|parentes|membros|moradores|pessoas)\b", target):
        issues.append("fidelidade_semantica_escopo (满门 reduzido ao edificio)")
    if "\u5ae1\u5973" in source_text and re.search(r"\bprimogenit[ao]\b", target) and not re.search(
        r"\blegitim[ao]\b", target
    ):
        issues.append("fidelidade_semantica_status (嫡女 confundido com primogenitura)")
    if "\u7cae\u8349" in source_text and re.search(r"\bfrutas?\b", target):
        issues.append("fidelidade_semantica_termo (粮草 traduzido como fruta)")
    if re.search(r"\u4e0d\u80fd\u8ba9(?:\u60a8|\u4f60)\u88ab\u4eba\u8bf4\u95f2\u8bdd", source_text):
        gossip = bool(re.search(r"\b(?:fal\w*|coment\w*|fofocas?|fofoqu\w*)\b", target))
        addressee = bool(re.search(r"\b(?:voce|senhor|majestade|seu\s+nome)\b", target))
        if not (gossip and addressee):
            issues.append("fidelidade_semantica_perspectiva (fofoca dirigida ao interlocutor)")
    return issues
