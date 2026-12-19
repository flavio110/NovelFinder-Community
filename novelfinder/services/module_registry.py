from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any

FOUNDATION_REGISTRY_VERSION = "1.1-foundation-1"

@dataclass(frozen=True, slots=True)
class ModuleDefinition:
    key: str
    label: str
    resource: str
    expensive: bool
    contract: str

MODULES = (
    ModuleDefinition("core", "Núcleo/Arquitetura", "cpu", False, "orquestração e contratos"),
    ModuleDefinition("checkpoint", "Estado/Checkpoint", "io", False, "retomada e invalidação mínima"),
    ModuleDefinition("io", "Safe I/O/SQLite", "io", False, "escrita atômica e handles fechados"),
    ModuleDefinition("resources", "Resource Guardian", "cpu", False, "orçamento de CPU/GPU/RAM"),
    ModuleDefinition("source", "Entrada de vídeo", "network", True, "fonte validada e retomável"),
    ModuleDefinition("transcription", "Transcrição", "gpu", True, "timestamps e cobertura"),
    ModuleDefinition("translation", "Tradução", "cpu", True, "QC e reparo seletivo"),
    ModuleDefinition("voice", "Personagens/Vozes", "gpu", True, "identidade e consistência"),
    ModuleDefinition("dubbing", "TTS/Dublagem", "gpu", True, "segmentos independentes"),
    ModuleDefinition("audio", "Áudio/Mixagem", "ffmpeg", True, "duração e loudness"),
    ModuleDefinition("vision", "Visão/Multimodal", "gpu", True, "execução sob demanda"),
    ModuleDefinition("research", "Pesquisa/Evidências", "network", False, "fontes e confiança"),
    ModuleDefinition("publication", "Publicação", "network", True, "upload retomável"),
    ModuleDefinition("business", "Monetização", "io", False, "custos, receita e margem"),
)


def module_catalog() -> list[dict[str, Any]]:
    return [asdict(item) for item in MODULES]


def module_by_key(key: str) -> dict[str, Any] | None:
    for item in MODULES:
        if item.key == key:
            return asdict(item)
    return None
