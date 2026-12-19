"""Canonical production vocabulary used by NovelFinder directors.

This module describes what the production system can do.  It deliberately
does not become another scheduler: execution continues through the existing
runtime capabilities and production services.  Directors use this catalogue
to reason about prerequisites, products, resources and approval boundaries.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from importlib import import_module
import inspect
from typing import Any, Iterable

from novelfinder.services.runtime_capabilities import runtime_capability_contracts


DIRECTOR_CAPABILITIES_VERSION = "1.0"


@dataclass(frozen=True)
class DirectorCapability:
    key: str
    title: str
    purpose: str
    module: str
    symbol: str
    role: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    resources: tuple[str, ...]
    prerequisites: tuple[str, ...] = ()
    preserves: tuple[str, ...] = ()
    approval_required: bool = False
    runtime_domain: str = ""


_SPECS: tuple[DirectorCapability, ...] = (
    DirectorCapability("transcription", "Transcrição e recuperação de falas", "Transcrever o áudio e recuperar lacunas verificáveis.", "novelfinder.services.transcription", "transcribe_video", "subtitle_editor", ("vídeo ou áudio",), ("transcrição com timecodes",), ("CPU/GPU", "Whisper"), preserves=("legendas incorporadas",), runtime_domain="audio_asr"),
    DirectorCapability("scene_analysis", "Análise visual de cenas", "Analisar cenas, cortes, personagens e texto visível.", "novelfinder.services.scene_analysis", "analyze_video_scenes", "picture_editor", ("vídeo",), ("relatório de cenas",), ("CPU/GPU",), prerequisites=("fonte local",)),
    DirectorCapability("ocr", "Leitura de texto na imagem", "Extrair texto visível como evidência complementar.", "novelfinder.services.ocr", "run_ocr", "subtitle_editor", ("quadros", "idiomas"), ("registros OCR",), ("CPU/GPU",), runtime_domain="vision_ocr"),
    DirectorCapability("research", "Pesquisa da obra", "Criar plano de pesquisa rastreável para contexto e identidade.", "novelfinder.services.research_brain", "build_explainable_research_plan", "researcher", ("dossiê", "consultas"), ("plano e evidências",), ("rede opcional", "IA opcional"), runtime_domain="research"),
    DirectorCapability("translation", "Tradução e adaptação", "Traduzir segmentos mantendo idioma, sentido e duração.", "novelfinder.services.local_translation", "translate_m2m100_batch", "translator_adapter", ("texto", "idioma de origem", "idioma de destino"), ("texto traduzido",), ("CPU/GPU", "modelo local"), prerequisites=("origem linguística confirmada",), runtime_domain="translation"),
    DirectorCapability("voice_analysis", "Análise de vozes e personagens", "Separar locutores e produzir perfis vocais para casting consistente.", "novelfinder.services.acoustic_voice", "analyze_original_audio_cast", "casting_director", ("áudio original", "segmentos"), ("locutores", "eventos acústicos", "referências"), ("CPU",), prerequisites=("transcrição com timecodes",), preserves=("identidade de personagem entre episódios",)),
    DirectorCapability("voice_casting", "Casting automático", "Associar personagens a vozes compatíveis e autorizadas.", "novelfinder.services.dubbing", "build_automatic_voice_cast", "casting_director", ("segmentos", "catálogo de vozes", "análise acústica"), ("mapa personagem-voz",), ("CPU", "IA opcional"), prerequisites=("vozes autorizadas",), preserves=("continuidade vocal",), approval_required=True),
    DirectorCapability("tts", "Síntese rápida de voz", "Gerar falas no idioma de destino pelo backend de produção ativo.", "novelfinder.services.dubbing", "create_voice_sample", "voice_actor", ("texto", "voz", "idioma", "ritmo"), ("WAV de fala",), ("CPU/GPU",), prerequisites=("casting válido",)),
    DirectorCapability("dubbing", "Dublagem e sincronismo", "Sintetizar, ajustar, misturar e montar a dublagem com retomada seletiva.", "novelfinder.services.dubbing_api", "create_dubbed_video_reviewed", "dubbing_director", ("vídeo", "segmentos traduzidos com decisão automática", "casting", "decisão vinculada ao hash"), ("áudio dublado", "vídeo dublado", "manifestos"), ("CPU/GPU", "FFmpeg", "TTS"), prerequisites=("tradução aceita pelo veredito semântico automático da versão atual",), preserves=("checkpoints", "cache de TTS", "duração do vídeo", "música e efeitos originais"), approval_required=True),
    DirectorCapability("audio_events", "Música, efeitos e ambiente originais", "Detectar e preservar eventos não falados na linha do tempo.", "novelfinder.services.acoustic_voice", "analyze_original_audio_cast", "sound_designer", ("áudio original", "segmentos"), ("janelas de preservação",), ("CPU",), prerequisites=("áudio original",), preserves=("música", "efeitos", "ambiente", "mastigação")),
    DirectorCapability("sfx_generation", "Geração local de efeitos", "Criar efeito original somente quando o original estiver ausente.", "novelfinder.services.original_sfx_synth", "synthesize_original_sfx", "sound_designer", ("tipo", "duração", "intensidade"), ("WAV estéreo", "manifesto"), ("CPU",), prerequisites=("evento ausente confirmado",), preserves=("efeito original quando existente",)),
    DirectorCapability("music_generation", "Geração de música original", "Criar trilha instrumental original para uma necessidade confirmada.", "novelfinder.services.original_music_synth", "synthesize_original_music", "sound_designer", ("clima", "duração", "intensidade"), ("WAV estéreo", "manifesto"), ("CPU",), prerequisites=("música ausente ou substituição autorizada",), preserves=("trilha original por padrão",)),
    DirectorCapability("cover", "Capa para YouTube", "Planejar e gerar capas originais, validar imagem e selecionar candidata.", "novelfinder.services.creative_cover_agent", "generate_local_covers", "picture_editor", ("contexto da obra", "estilo", "modelo configurado"), ("capas 1280x720",), ("GPU", "modelo de imagem"), prerequisites=("modelo disponível",), approval_required=True),
    DirectorCapability("multilingual_media", "Produção multilíngue", "Coordenar tradução, legenda e dublagem por idioma com reaproveitamento.", "novelfinder.services.global_media", "prepare_multilingual_media", "localization_producer", ("idiomas", "transcrição", "vídeo"), ("artefatos por idioma",), ("CPU/GPU", "disco", "TTS"), prerequisites=("fonte e transcrição",), preserves=("artefatos válidos no disco", "checkpoints"), runtime_domain="media"),
    DirectorCapability("artifact_recovery", "Recuperação de artefatos", "Reconstruir o estado da interface a partir de arquivos finais válidos.", "novelfinder.services.artifact_recovery", "recover_dubbing_artifacts", "assistant_editor", ("diretório do projeto",), ("estado reconciliado",), ("disco",), preserves=("arquivos finais", "hashes")),
    DirectorCapability("final_validation", "Validação final", "Validar duração, codecs e integridade antes de liberar entrega.", "novelfinder.services.video_engine_v2", "validate_output", "quality_controller", ("vídeo final",), ("relatório de validação",), ("FFprobe",), prerequisites=("mestre montado",), approval_required=True),
    DirectorCapability("publication_package", "Pacote de publicação", "Preparar metadados, faixas e pacote local para revisão.", "novelfinder.services.youtube_publish", "prepare_publication_package", "publication_operator", ("mestre aprovado", "metadados"), ("pacote local",), ("disco",), prerequisites=("validação final",), approval_required=True),
)

_BY_KEY = {spec.key: spec for spec in _SPECS}


def _resolve(spec: DirectorCapability) -> Any:
    return getattr(import_module(spec.module), spec.symbol)


def director_capability_catalog(*, check_available: bool = True) -> dict[str, dict[str, Any]]:
    """Return the director's truthful, read-only production vocabulary."""
    runtime = runtime_capability_contracts()
    result: dict[str, dict[str, Any]] = {}
    for spec in _SPECS:
        row = asdict(spec)
        for field in ("inputs", "outputs", "resources", "prerequisites", "preserves"):
            row[field] = list(row[field])
        row["available"] = None
        row["signature"] = ""
        if check_available:
            try:
                target = _resolve(spec)
                row["available"] = callable(target)
                row["signature"] = str(inspect.signature(target))
            except Exception as exc:
                row["available"] = False
                row["error"] = f"{type(exc).__name__}: {exc}"
        if spec.runtime_domain:
            row["runtime_contract"] = runtime.get(spec.runtime_domain, {})
        result[spec.key] = row
    return result


def director_capability(key: str) -> dict[str, Any]:
    catalog = director_capability_catalog()
    normalized = str(key or "").strip()
    if normalized not in catalog:
        raise KeyError(normalized)
    return catalog[normalized]


def director_capabilities_for_roles(roles: Iterable[str]) -> list[dict[str, Any]]:
    wanted = {str(role) for role in roles}
    return [row for row in director_capability_catalog().values() if row["role"] in wanted]


def validate_director_plan(steps: Iterable[str]) -> dict[str, Any]:
    """Check a proposed plan without executing or changing production state."""
    catalog = director_capability_catalog()
    requested = [str(step).strip() for step in steps if str(step).strip()]
    unknown = [step for step in requested if step not in catalog]
    unavailable = [step for step in requested if step in catalog and not catalog[step]["available"]]
    approvals = [step for step in requested if step in catalog and catalog[step]["approval_required"]]
    return {
        "version": DIRECTOR_CAPABILITIES_VERSION,
        "valid": not unknown and not unavailable,
        "steps": requested,
        "unknown": unknown,
        "unavailable": unavailable,
        "approval_required": approvals,
        "preservation_contract": sorted({item for step in requested if step in catalog for item in catalog[step]["preserves"]}),
    }
