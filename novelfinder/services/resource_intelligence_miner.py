from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from novelfinder.services.consistency_fabric import write_state_json
"""Economical discovery of useful resources with official-source verification.

AI may propose and rank names, but it cannot approve a source, license, hash,
commercial policy or spending. Those gates remain deterministic.
"""

import hashlib
import importlib.metadata
import json
import re
import sqlite3
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


VERSION = "1.0.1-resource-intelligence-miner-r1.3"
PYPI_HOST = "pypi.org"
PACKAGE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,126}[A-Za-z0-9])?$")


@dataclass(frozen=True)
class Candidate:
    package: str
    category: str
    capability: str
    priority: int
    automatic: bool = False
    reason: str = ""


# The catalog guarantees useful work even when no AI or search API is online.
# System/driver-sensitive candidates are discovered but never auto-installed.
CATALOG = (
    Candidate("rapidfuzz", "translation", "fuzzy_text", 100),
    Candidate("pysubs2", "translation", "subtitle_srt_ass", 98),
    Candidate("webvtt-py", "translation", "subtitle_vtt", 96),
    Candidate("jiwer", "transcription", "transcription_wer", 94),
    Candidate("ftfy", "translation", "text_repair", 92),
    Candidate("lingua-language-detector", "translation", "language_detection", 90),
    Candidate("pyloudnorm", "audio", "loudness_analysis", 75),
    Candidate("noisereduce", "audio", "noise_reduction", 72),
    Candidate("imagehash", "image_generation", "visual_deduplication", 68),
    Candidate("beautifulsoup4", "research", "web_document_parser", 66),
    Candidate("ddgs", "web_search", "privacy_search", 64),
    Candidate("av", "video_generation", "media_container_io", 62),
    Candidate("opencv-python-headless", "video_generation", "computer_vision", 58, False, "large_binary_review"),
    Candidate("pytesseract", "ocr", "ocr_bridge", 56, False, "external_tesseract_required"),
    Candidate("edge-tts", "tts", "online_tts", 54, False, "provider_terms_and_network_review"),
    Candidate("diffusers", "image_generation", "image_video_models", 52, False, "model_disk_and_gpu_review"),
    Candidate("ctranslate2", "translation", "accelerated_inference", 55, False, "model_and_hardware_review"),
    Candidate("onnxruntime-gpu", "compute_gpu", "onnx_gpu", 50, False, "cuda_compatibility_review"),
    Candidate("cupy-cuda12x", "compute_gpu", "cuda_arrays", 45, False, "driver_compatibility_review"),
    Candidate("faster-whisper", "transcription", "fast_transcription", 40, False, "model_disk_and_gpu_review"),
)

PERMISSIVE = ("mit", "apache", "bsd", "isc", "mpl", "mozilla public license", "python software foundation", "psf", "unlicense", "cc0")
RESTRICTIVE = ("proprietary", "non-commercial", "noncommercial", "research only", "agpl", "gpl", "lgpl")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm(value: str) -> str:
    return re.sub(r"[-_.]+", "-", str(value or "")).casefold()


def _license(info: dict[str, Any]) -> tuple[bool, str]:
    classifiers = info.get("classifiers") if isinstance(info.get("classifiers"), list) else []
    text = " | ".join(str(item or "") for item in (info.get("license_expression"), info.get("license"), *classifiers) if item).casefold()
    if not text or any(marker in text for marker in RESTRICTIVE):
        return False, text[:1000] or "unknown"
    return any(marker in text for marker in PERMISSIVE), text[:1000]


class _ClosingConnection(sqlite3.Connection):
    """SQLite connection whose context manager also closes the OS handle.

    sqlite3.Connection.__exit__ commits/rolls back but does not close by default.
    On Windows that can keep resources.sqlite locked and break temporary cleanup.
    """
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class ResourceIntelligenceMiner:
    def __init__(self, root: Path | str, *, opener: Callable[..., Any] | None = None) -> None:
        self.root = Path(root).resolve()
        self.db = self.root / "data" / "free_resource_hunter" / "resources.sqlite"
        self.report = self.root / "diagnostics" / "resource_mining_latest.json"
        self._opener = opener or urllib.request.urlopen

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db, timeout=30, factory=_ClosingConnection)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def installed_distributions(self) -> set[str]:
        return {_norm(dist.metadata.get("Name") or "") for dist in importlib.metadata.distributions()}

    def _fetch(self, package: str, timeout: int = 2) -> dict[str, Any]:
        url = f"https://{PYPI_HOST}/pypi/{urllib.parse.quote(package, safe='')}/json"
        request = urllib.request.Request(url, headers={"User-Agent": f"NovelFinder/{VERSION}"})
        with self._opener(request, timeout=timeout) as response:
            final = urllib.parse.urlparse(str(response.geturl()))
            if final.scheme != "https" or (final.hostname or "").casefold() != PYPI_HOST:
                raise RuntimeError("untrusted_pypi_redirect")
            raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise RuntimeError("pypi_metadata_too_large")
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict) or not isinstance(value.get("info"), dict):
            raise RuntimeError("invalid_pypi_metadata")
        return value

    def _store(self, candidate: Candidate, metadata: dict[str, Any]) -> dict[str, Any]:
        info = metadata["info"]
        name = str(info.get("name") or candidate.package)
        version = str(info.get("version") or "")
        if _norm(name) != _norm(candidate.package) or not version:
            raise RuntimeError("pypi_identity_mismatch")
        license_ok, license_text = _license(info)
        automatic = policy_dynamic_value('dyn_e3b24e436cd7f08e341fc15e', bool(candidate.automatic and license_ok))
        status = "verified" if automatic else "review_required"
        reason = candidate.reason or ("" if license_ok else "license_requires_review")
        url = f"https://pypi.org/project/{name}/{version}/"
        resource_id = hashlib.sha256(f"pypi|{_norm(name)}|pypi.org".encode()).hexdigest()
        score = float(candidate.priority if automatic else min(candidate.priority, 49))
        now = _now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO resources(resource_id,name,provider,url,domain,category,free_type,description,
                    license_name,commercial_use,adult_content_policy,api_available,api_key_required,
                    registration_required,local_capable,open_source,free_limit,verification_status,
                    signup_state,score,source_query,source_engine,evidence_url,discovered_at,last_verified_at,active,notes)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(resource_id) DO UPDATE SET url=excluded.url,description=excluded.description,
                    license_name=excluded.license_name,verification_status=excluded.verification_status,
                    score=excluded.score,evidence_url=excluded.evidence_url,last_verified_at=excluded.last_verified_at,
                    active=1,notes=excluded.notes
                """,
                (resource_id,name,"PyPI",url,"pypi.org",candidate.category,"open_source_local",
                 str(info.get("summary") or "")[:8000],license_text,"allowed","legal_adult_allowed",0,0,0,1,1,
                 "local; no usage fee",status,"ready" if automatic else "human_required",score,
                 "economic capability gap","pypi_official_json",url,now,now,1,reason),
            )
            connection.execute(
                "INSERT INTO resource_capabilities(resource_id,capability,confidence,verified) VALUES(?,?,?,?) "
                "ON CONFLICT(resource_id,capability) DO UPDATE SET confidence=excluded.confidence,verified=excluded.verified",
                (resource_id,candidate.capability,0.98 if automatic else 0.65,int(automatic)),
            )
            connection.commit()
        return {"package": name, "version": version, "state": status, "capability": candidate.capability, "reason": reason}

    def _ai_suggestions(self, limit: int) -> tuple[list[Candidate], str]:
        try:
            from novelfinder.services.api_credentials import load_api_credentials
            from novelfinder.services.research_ai import ResearchAIClient
            credentials = load_api_credentials()
            client = ResearchAIClient(
                openrouter_api_key=credentials.get("OPENROUTER_API_KEY", ""), openrouter_model="openrouter/free",
                gemini_api_key=credentials.get("GEMINI_API_KEY", ""), gemini_model="auto", timeout=25,
                ollama_enabled=True, prefer_local=True, allow_local_only=True,
            )
            result = client.chat_json(
                system="Você seleciona somente pacotes Python úteis ao pipeline multimídia. Não invente nomes.",
                user="Sugira pacotes PyPI leves ou aceleradores para tradução, legendas, TTS, STT, OCR, áudio, vídeo, pesquisa e GPU. Retorne no máximo %d nomes." % limit,
                schema={"type":"object","properties":{"packages":{"type":"array","items":{"type":"string"}}},"required":["packages"]},
                schema_name="resource_package_candidates",max_tokens=500,temperature=0.0,
            )
            items = result.get("packages") if isinstance(result, dict) else []
            candidates = [Candidate(str(name), "other", "ai_suggested", 35, False, "ai_suggestion_requires_capability_review") for name in (items or []) if PACKAGE_RE.fullmatch(str(name))]
            provider = policy_dynamic_value('dyn_28434efc0370b15f8cdffb0e', str((result.get("_openrouter") or {}).get("provider") or "ai") if isinstance(result, dict) else "ai")
            return candidates[:limit], provider
        except Exception as exc:
            return [], f"deterministic_fallback:{type(exc).__name__}"

    def mine(self, *, maximum: int = 8, use_ai: bool = True) -> dict[str, Any]:
        maximum = max(1, min(30, int(maximum)))
        installed = self.installed_distributions()
        ai_candidates, ai_provider = self._ai_suggestions(6) if use_ai else ([], "disabled")
        ordered = sorted((*CATALOG, *ai_candidates), key=lambda item: item.priority, reverse=True)
        seen: set[str] = set()
        outcomes: list[dict[str, Any]] = []
        checked = 0
        for candidate in ordered:
            normalized = _norm(candidate.package)
            if normalized in seen:
                continue
            seen.add(normalized)
            if normalized in installed:
                outcomes.append({"package": candidate.package, "state": "available_in_main_environment", "capability": candidate.capability})
                continue
            if checked >= maximum:
                break
            checked += 1
            try:
                outcomes.append(self._store(candidate, self._fetch(candidate.package)))
            except Exception as exc:
                outcomes.append({"package": candidate.package, "state": "unavailable", "reason": type(exc).__name__})
        report = {"version": VERSION,"searched": checked,"ai_provider": ai_provider,"outcomes": outcomes,"expensive_media_processed":False,"generated_at":_now()}
        self.report.parent.mkdir(parents=True, exist_ok=True)
        write_state_json(
            self.report,
            report,
            domain='resource_intelligence_miner_report',
            critical=False,
        )
        return report
