from __future__ import annotations

from typing import Any


INVESTIGATOR_SYSTEM = """
Você é um investigador especializado em Web Novels, Light Novels, Manhuas,
Donghuas, Animes e Webtoons, especialmente obras chinesas.

REGRAS OBRIGATÓRIAS:
1. Nunca use o título, a descrição ou a thumbnail do vídeo como prova.
2. Use apenas transcrição, OCR, falas, nomes, locais, técnicas, organizações,
   acontecimentos e fontes de pesquisa.
3. Nunca invente. Diferencie fatos observados, inferências e dados de fontes.
4. Considere variações de tradução, pinyin, nomes adaptados e homônimos.
5. Não confirme uma obra sem evidências exclusivas suficientes.
6. Quando não houver evidência suficiente, marque identified=false.
7. O campo confidence deve refletir a força real das evidências.
8. Responda de forma concisa. Não explique seu raciocínio interno.
9. Preserve caracteres chineses e frases realmente observadas.
""".strip()


_STRING_ARRAY: dict[str, Any] = {
    "type": "array",
    "items": {"type": "string"},
}


CHUNK_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "observed_facts": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 10,
        },
        "characters": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "aliases": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 4,
                    },
                    "role": {"type": "string"},
                    "evidence": {"type": "string"},
                },
                "required": ["name", "aliases", "role", "evidence"],
            },
        },
        "relationships": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 10,
        },
        "locations": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 10,
        },
        "organizations": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 10,
        },
        "techniques_powers_items": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 10,
        },
        "systems": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 8,
        },
        "chronology": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 10,
        },
        "unique_phrases": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 8,
        },
        "languages_detected": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 5,
        },
        "search_queries": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 8,
        },
    },
    "required": [
        "observed_facts",
        "characters",
        "relationships",
        "locations",
        "organizations",
        "techniques_powers_items",
        "systems",
        "chronology",
        "unique_phrases",
        "languages_detected",
        "search_queries",
    ],
}


_IDENTIFICATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "original_name": {"type": "string"},
        "chinese_name": {"type": "string"},
        "english_name": {"type": "string"},
        "portuguese_name": {"type": "string"},
        "author": {"type": "string"},
        "official_platform": {"type": "string"},
        "publisher": {"type": "string"},
        "year": {"type": "string"},
        "status": {"type": "string"},
        "chapter_count": {"type": "string"},
        "genres": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 10,
        },
        "tags": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 12,
        },
        "adaptations": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 10,
        },
    },
    "required": [
        "original_name",
        "chinese_name",
        "english_name",
        "portuguese_name",
        "author",
        "official_platform",
        "publisher",
        "year",
        "status",
        "chapter_count",
        "genres",
        "tags",
        "adaptations",
    ],
}


FINAL_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "identified": {"type": "boolean"},
        "confidence": {"type": "integer", "minimum": 0, "maximum": 100},
        "identification": _IDENTIFICATION_SCHEMA,
        "correspondence": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "approximate_chapter": {"type": "string"},
                "volume": {"type": "string"},
                "arc": {"type": "string"},
                "event": {"type": "string"},
            },
            "required": ["approximate_chapter", "volume", "arc", "event"],
        },
        "observed_evidence": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 15,
        },
        "source_supported_facts": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 15,
        },
        "inferences": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 12,
        },
        "conflicts_or_gaps": {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": 12,
        },
        "top_candidates": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "compatibility": {
                        "type": "integer",
                        "minimum": 0,
                        "maximum": 100,
                    },
                    "matching_points": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 8,
                    },
                    "differences": {
                        "type": "array",
                        "items": {"type": "string"},
                        "maxItems": 8,
                    },
                    "reason": {"type": "string"},
                },
                "required": [
                    "name",
                    "compatibility",
                    "matching_points",
                    "differences",
                    "reason",
                ],
            },
        },
        "entities": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "characters": _STRING_ARRAY,
                "relationships": _STRING_ARRAY,
                "locations": _STRING_ARRAY,
                "organizations": _STRING_ARRAY,
                "techniques_powers_items": _STRING_ARRAY,
                "systems": _STRING_ARRAY,
                "chronology": _STRING_ARRAY,
            },
            "required": [
                "characters",
                "relationships",
                "locations",
                "organizations",
                "techniques_powers_items",
                "systems",
                "chronology",
            ],
        },
        "where_to_read": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "official": _STRING_ARRAY,
                "legal_alternatives": _STRING_ARRAY,
            },
            "required": ["official", "legal_alternatives"],
        },
        "technical_summary": {"type": "string"},
    },
    "required": [
        "identified",
        "confidence",
        "identification",
        "correspondence",
        "observed_evidence",
        "source_supported_facts",
        "inferences",
        "conflicts_or_gaps",
        "top_candidates",
        "entities",
        "where_to_read",
        "technical_summary",
    ],
}


def build_chunk_prompt(chunk: str, chunk_number: int, total_chunks: int) -> str:
    return f"""
Analise o trecho {chunk_number} de {total_chunks} da transcrição.

Extraia somente o que está realmente presente.
Preserve nomes chineses, nomes transliterados e frases exclusivas.
Crie consultas curtas combinando pelo menos duas evidências, como:
nome + local, nome + cargo, nome + evento ou frase + organização.
Nunca pesquise apenas o nome do protagonista.

Limites:
- frases curtas;
- no máximo 10 itens por lista;
- cada evidência deve caber em uma linha;
- não repita informações;
- não escreva texto fora da estrutura solicitada.

TRANSCRIÇÃO:
{chunk}
""".strip()


def build_final_prompt(
    chunk_analyses_json: str,
    ocr_json: str,
    search_results_json: str,
) -> str:
    return f"""
Produza a identificação final comparando cuidadosamente todas as evidências.

O título do vídeo foi deliberadamente omitido e não pode ser usado.
Resultados de busca são pistas, não provas automáticas. Compare personagens,
locais, organizações, frases, técnicas, cronologia e sistema.

Se não for possível confirmar:
- identified=false;
- deixe campos não confirmados vazios;
- apresente candidatos reais somente quando aparecerem nas fontes;
- explique lacunas e conflitos;
- não transforme hipótese em fato.

ESCALA DE CONFIANÇA:
95–100: confirmação por múltiplas evidências exclusivas.
80–94: correspondência forte com pequenas lacunas.
60–79: provável, mas ambígua.
40–59: hipótese limitada.
Abaixo de 40: insuficiente para afirmar.

Use frases concisas e não escreva texto fora da estrutura solicitada.

ANÁLISES DA TRANSCRIÇÃO:
{chunk_analyses_json}

OCR DOS FRAMES:
{ocr_json}

RESULTADOS DA PESQUISA:
{search_results_json}
""".strip()


def build_final_tagged_prompt(
    chunk_analyses_json: str,
    ocr_json: str,
    search_results_json: str,
) -> str:
    return f"""
Compare cuidadosamente as evidências e produza um relatório final.

O título, a descrição e a thumbnail do vídeo foram omitidos e não podem ser
usados. Não invente. Resultados de busca são pistas e só devem ser tratados
como fatos quando realmente sustentarem a correspondência.

Responda em texto simples usando EXATAMENTE os marcadores abaixo.
Use uma linha por item nas seções de lista.
Não use JSON, tabela, bloco de código ou markdown adicional.
Campos desconhecidos devem ficar vazios.

IDENTIFIED: SIM ou NAO
CONFIDENCE: número de 0 a 100
ORIGINAL_NAME:
CHINESE_NAME:
ENGLISH_NAME:
PORTUGUESE_NAME:
AUTHOR:
OFFICIAL_PLATFORM:
PUBLISHER:
YEAR:
STATUS:
CHAPTER_COUNT:
GENRES:
TAGS:
ADAPTATIONS:
APPROXIMATE_CHAPTER:
VOLUME:
ARC:
EVENT:

OBSERVED_EVIDENCE:
- evidência observada no vídeo

SOURCE_SUPPORTED_FACTS:
- fato realmente sustentado pelos resultados de pesquisa

INFERENCES:
- inferência claramente marcada

CONFLICTS_OR_GAPS:
- lacuna, conflito ou informação não confirmada

TOP_CANDIDATES:
- Nome da obra | compatibilidade de 0 a 100 | motivo | pontos em comum separados por ; | diferenças separadas por ;

CHARACTERS:
- personagem

RELATIONSHIPS:
- relação

LOCATIONS:
- local

ORGANIZATIONS:
- organização

TECHNIQUES_POWERS_ITEMS:
- técnica, poder, arma ou item

SYSTEMS:
- sistema de poder ou elemento narrativo

CHRONOLOGY:
- acontecimento em ordem

OFFICIAL_READING:
- plataforma ou página oficial confirmada

LEGAL_ALTERNATIVES:
- alternativa legal confirmada

TECHNICAL_SUMMARY:
Escreva uma conclusão objetiva, explicando por que a identificação foi ou não
confirmada. Não revele raciocínio interno passo a passo.

ESCALA:
95–100: múltiplas evidências exclusivas confirmadas.
80–94: correspondência forte, pequenas lacunas.
60–79: provável, mas ambígua.
40–59: hipótese limitada.
0–39: insuficiente para afirmar.

ANÁLISES DA TRANSCRIÇÃO:
{chunk_analyses_json}

OCR DOS FRAMES:
{ocr_json}

RESULTADOS DA PESQUISA:
{search_results_json}
""".strip()


def build_chunk_tagged_prompt(
    chunk: str,
    chunk_number: int,
    total_chunks: int,
) -> str:
    return f"""
Analise o trecho {chunk_number} de {total_chunks}.

Responda em texto simples usando EXATAMENTE os marcadores abaixo.
Não use JSON. Não use tabela. Use uma linha por item.
Preserve caracteres chineses e indique incerteza quando o áudio estiver ruim.

FACTS:
- fato realmente observado

CHARACTERS:
- nome | aliases separados por ; | papel | evidência curta

RELATIONSHIPS:
- relação

LOCATIONS:
- local

ORGANIZATIONS:
- organização

TECHNIQUES_POWERS_ITEMS:
- técnica, poder, arma ou item

SYSTEMS:
- sistema narrativo, político ou de poder

CHRONOLOGY:
- acontecimento em ordem

UNIQUE_PHRASES:
- frase chinesa curta e distintiva

LANGUAGES:
- idioma

SEARCH_QUERIES:
- consulta com pelo menos duas evidências
- use caracteres chineses quando existirem
- combine nome + local, nome + organização ou frase + acontecimento
- inclua 小说 ou 原著 em algumas consultas
- nunca use somente um nome

TRANSCRIÇÃO:
{chunk}
""".strip()
