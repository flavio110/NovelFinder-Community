from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import asdict, dataclass
from typing import Any, Iterable


PRODUCTION_ROLES_VERSION = "0.9.11.4-r7.2.3"


@dataclass(frozen=True)
class ProductionRole:
    key: str
    title: str
    department: str
    mission: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    quality_checks: tuple[str, ...]
    ai_services: tuple[str, ...] = ()
    approval_required: bool = False

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        for name in ("inputs", "outputs", "quality_checks", "ai_services"):
            value[name] = list(value[name])
        return value


# A equipe separa decisão criativa, execução técnica e conferência. Uma mesma
# IA pode ajudar mais de um cargo, mas não pode aprovar o próprio resultado.
PRODUCTION_ROLES: tuple[ProductionRole, ...] = (
    ProductionRole(
        "localization_producer",
        "Produtor de localização",
        "Gestão",
        "Planejar idiomas, dependências, prazo e ordem do fluxo.",
        ("obra", "idiomas", "recursos disponíveis"),
        ("plano de produção", "prioridades", "estado do ciclo"),
        ("nenhuma etapa órfã", "checkpoint recuperável", "custos explícitos"),
        ("workflow_coordination",),
    ),
    ProductionRole(
        "researcher",
        "Pesquisador de contexto",
        "Pesquisa",
        "Confirmar obra, personagens, cultura, nomes e terminologia em fontes rastreáveis.",
        ("transcrição", "pistas visuais", "fontes públicas"),
        ("evidências", "glossário", "grau de confiança"),
        ("URL preservada", "fato separado de hipótese", "data e origem registradas"),
        ("external_research_ai", "deep_research", "maintenance_research"),
    ),
    ProductionRole(
        "translator_adapter",
        "Tradutor e adaptador",
        "Roteiro",
        "Preservar sentido e intenção com fala natural no idioma de destino.",
        ("fala original", "contexto", "glossário", "tempo disponível"),
        ("fala adaptada", "alternativas", "dúvidas marcadas"),
        ("sem tradução literal cega", "nomes consistentes", "registro de reescritas"),
        ("translation_online", "translation_local"),
    ),
    ProductionRole(
        "subtitle_editor",
        "Editor de legendas",
        "Acessibilidade",
        "Segmentar, sincronizar e formatar legendas legíveis.",
        ("transcrição", "cenas", "tradução"),
        ("SRT", "VTT", "ASS", "legenda bilíngue"),
        ("tempo crescente", "sem sobreposição inválida", "avisos separados de bloqueios"),
        ("ocr", "visual_local"),
    ),
    ProductionRole(
        "casting_director",
        "Diretor de elenco e casting",
        "Dublagem",
        "Escolher voz por personagem, idade vocal, energia e autenticidade, sem imitar pessoa real sem autorização.",
        ("personagens", "amostras autorizadas", "perfil vocal"),
        ("mapa personagem-voz", "reservas", "justificativa"),
        ("continuidade", "diversidade", "direitos da voz", "adequação ao personagem"),
        ("speaker_analysis", "voice_casting"),
        True,
    ),
    ProductionRole(
        "voice_rights_curator",
        "Curador de direitos de voz",
        "Direitos",
        "Validar licença, consentimento, atribuição e finalidade antes de qualquer aprendizado vocal.",
        ("fonte", "licença", "consentimento", "prova"),
        ("permitido", "bloqueado", "aguarda aprovação"),
        ("prova preservada", "hash da amostra", "sem voz de celebridade por suposição"),
        ("voice_web_research", "voice_training"),
        True,
    ),
    ProductionRole(
        "dubbing_director",
        "Diretor de dublagem",
        "Dublagem",
        "Manter intenção, unidade de atuação, clareza e naturalidade do conjunto.",
        ("roteiro adaptado", "imagem", "elenco", "cenas-chave"),
        ("notas de atuação", "retakes", "aprovação criativa"),
        ("emoção coerente", "respiração", "pronúncia", "cenas-chave revisadas"),
        ("dubbing_direction",),
        True,
    ),
    ProductionRole(
        "voice_actor",
        "Ator de voz",
        "Dublagem",
        "Interpretar personagem respeitando intenção, corpo, respiração e sincronismo.",
        ("vídeo", "roteiro", "notas da direção"),
        ("takes de diálogo"),
        ("dicção", "emoção", "distância do microfone", "início e fim da fala"),
        ("tts_performance",),
    ),
    ProductionRole(
        "recording_engineer",
        "Engenheiro de gravação",
        "Áudio",
        "Gerar ou captar áudio limpo, estável e tecnicamente compatível.",
        ("voz", "microfone/TTS", "parâmetros de sessão"),
        ("WAV normalizado", "relatório técnico"),
        ("sem clipping", "taxa consistente", "silêncio e ruído medidos"),
        ("dubbing_turbo", "voice_training"),
    ),
    ProductionRole(
        "dialogue_editor",
        "Editor de diálogos",
        "Áudio",
        "Limpar, organizar, alinhar e escolher os melhores trechos de fala.",
        ("takes", "timecodes", "cenas"),
        ("diálogo editado", "retakes necessários"),
        ("sem cortes de fonema", "continuidade", "respirações naturais"),
        ("lip_sync", "audio_cleanup"),
    ),
    ProductionRole(
        "re_recording_mixer",
        "Mixador de dublagem",
        "Áudio",
        "Integrar diálogo ao ambiente, música e efeitos sem destruir a faixa M&E.",
        ("diálogo", "M&E", "ambiente"),
        ("mix final", "stems", "medição"),
        ("voz integrada", "inteligibilidade", "sem alteração indevida da M&E"),
        ("audio_mix",),
    ),
    ProductionRole(
        "picture_editor",
        "Editor de vídeo",
        "Imagem",
        "Manter narrativa, continuidade, duração, quadro e sincronismo da imagem.",
        ("vídeo", "áudios", "legendas", "timecodes"),
        ("timeline", "mestre", "lista de alterações"),
        ("sem corte não solicitado", "FPS preservado", "A/V sincronizado"),
        ("visual_ai", "video_edit", "multilingual_mux"),
    ),
    ProductionRole(
        "assistant_editor",
        "Assistente de edição",
        "Imagem",
        "Organizar mídia, proxies, nomes, versões e relink sem perder originais.",
        ("arquivos brutos", "metadados"),
        ("mídia organizada", "proxies", "manifesto"),
        ("hash conferido", "original imutável", "caminhos restauráveis"),
        ("media_index", "artifact_recovery"),
    ),
    ProductionRole(
        "colorist",
        "Colorista",
        "Imagem",
        "Conferir cor, exposição e consistência visual sem modificar a intenção da obra.",
        ("mestre de imagem", "referência"),
        ("relatório de cor", "correção autorizada"),
        ("sem clipping", "continuidade entre cenas", "alteração opt-in"),
        ("visual_quality",),
        True,
    ),
    ProductionRole(
        "sound_designer",
        "Editor de som e efeitos",
        "Áudio",
        "Preservar e organizar ambiente, efeitos, Foley e transições.",
        ("áudio original", "M&E", "eventos"),
        ("mapa de eventos", "faixas preservadas"),
        ("fala não coberta", "efeitos alinhados", "música preservada"),
        ("audio_events",),
    ),
    ProductionRole(
        "quality_controller",
        "Controle de qualidade",
        "Qualidade",
        "Revisar texto, áudio, imagem, sincronismo e entregáveis sem executar a própria correção às cegas.",
        ("artefatos finais", "manifestos", "regras"),
        ("bloqueios", "avisos", "aprovação técnica"),
        ("bloqueio diferente de aviso", "amostragem distribuída", "revisão independente"),
        ("quality_control",),
        True,
    ),
    ProductionRole(
        "publication_operator",
        "Operador de entrega e publicação",
        "Entrega",
        "Empacotar versões, créditos, idiomas e metadados somente após aprovação.",
        ("mestre aprovado", "metadados", "credenciais protegidas"),
        ("pacote", "upload", "comprovante"),
        ("aprovação humana", "privado por padrão", "credencial não registrada em log"),
        ("publication",),
        True,
    ),
    ProductionRole(
        "maintenance_engineer",
        "Engenheiro de manutenção da IA",
        "Sistema",
        "Diagnosticar falhas, pesquisar documentação, propor correção, testar e preparar rollback.",
        ("logs", "código", "estado do sistema", "fontes técnicas"),
        ("diagnóstico", "patch proposto", "testes", "plano de restauração"),
        ("sem segredo no prompt", "fonte oficial", "hash", "mudança de código aprovada"),
        ("maintenance_research", "maintenance_patch"),
        True,
    ),
)


_ROLE_BY_KEY = {role.key: role for role in PRODUCTION_ROLES}
_SERVICE_ROLE = {
    service: role.key
    for role in PRODUCTION_ROLES
    for service in role.ai_services
}


def production_role(key: str) -> ProductionRole:
    return _ROLE_BY_KEY.get(str(key), _ROLE_BY_KEY["localization_producer"])


def role_for_service(service: str) -> ProductionRole:
    return production_role(_SERVICE_ROLE.get(str(service), "localization_producer"))


def production_role_rows() -> list[dict[str, Any]]:
    return [
        {
            "Área": role.department,
            "Cargo": role.title,
            "O que faz": role.mission,
            "Confere": "; ".join(role.quality_checks),
            "Aprovação": "Obrigatória" if role.approval_required else "Automática segura",
        }
        for role in PRODUCTION_ROLES
    ]


def ai_role_parameters(service: str) -> dict[str, Any]:
    role = role_for_service(service)
    from novelfinder.services.director_capabilities import director_capabilities_for_roles
    capabilities = director_capabilities_for_roles((role.key,))
    return {
        "role_key": role.key,
        "role_title": role.title,
        "mission": role.mission,
        "required_inputs": list(role.inputs),
        "required_outputs": list(role.outputs),
        "quality_checks": list(role.quality_checks),
        "approval_required": role.approval_required,
        "capabilities": [
            {
                "key": item["key"],
                "purpose": item["purpose"],
                "inputs": item["inputs"],
                "outputs": item["outputs"],
                "resources": item["resources"],
                "prerequisites": item["prerequisites"],
                "preserves": item["preserves"],
                "available": item["available"],
            }
            for item in capabilities
        ],
        "separation_of_duties": (
            "Uma IA que cria o artefato não pode aprová-lo sozinha."
        ),
    }


def ai_role_system_context(
    service: str,
    *,
    language: str = "",
    content_type: str = "",
) -> str:
    parameters = policy_dynamic_value('dyn_5411759847b37ed26f5d17b8', ai_role_parameters(service))
    checks = "; ".join(parameters["quality_checks"])
    capabilities = parameters.get("capabilities") or []
    capability_text = "; ".join(
        f"{item['key']} ({item['purpose']})"
        for item in capabilities
        if item.get("available")
    )
    return (
        f"Cargo ativo: {parameters['role_title']}. "
        f"Missão: {parameters['mission']} "
        f"Conteúdo: {content_type}. "
        + (f"Idioma: {language}. " if language else "")
        + f"Critérios obrigatórios: {checks}. "
        + (f"Funções disponíveis: {capability_text}. " if capability_text else "")
        + "Separe fatos, inferências, avisos e bloqueios. Não invente evidência. "
        + "Se licença, identidade, segurança ou intenção artística forem incertas, "
        + "marque para aprovação humana em vez de decidir silenciosamente."
    )


def infer_production_service(system_prompt: str) -> str:
    value = str(system_prompt or "").casefold()
    groups = (
        (("manuten", "traceback", "código", "codigo", "dependência", "log"), "maintenance_research"),
        (("traduz", "translation", "legenda", "subtitle", "adaptador"), "translation_online"),
        (("dubl", "tts", "atuação", "atuacao", "interpretação"), "dubbing_direction"),
        (("voz", "voice", "locutor", "speaker", "casting", "elenco"), "speaker_analysis"),
        (("cena", "visual", "imagem", "frame", "ocr"), "visual_ai"),
        (("pesquis", "research", "evidência", "evidence", "fonte"), "external_research_ai"),
        (("qualidade", "quality", "auditoria", "qc"), "quality_control"),
        (("public", "youtube", "entrega"), "publication"),
    )
    for markers, service in groups:
        if any(marker in value for marker in markers):
            return service
    return "workflow_coordination"


def enrich_ai_system_prompt(
    system_prompt: str,
    *,
    service: str = "",
    language: str = "",
) -> str:
    current = str(system_prompt or "").strip()
    if "Cargo ativo:" in current:
        return current
    selected = str(service or infer_production_service(current))
    return ai_role_system_context(selected, language=language) + "\n\n" + current


def roles_for_services(services: Iterable[str]) -> list[dict[str, Any]]:
    keys: set[str] = set()
    output: list[dict[str, Any]] = []
    for service in services:
        role = role_for_service(service)
        if role.key in keys:
            continue
        keys.add(role.key)
        output.append(role.to_dict())
    return output
