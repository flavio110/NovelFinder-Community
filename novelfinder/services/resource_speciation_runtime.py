from __future__ import annotations

from pathlib import Path
from typing import Any
import hashlib
import json
import math
import re


VERSION = "1.0.1-resource-speciation-runtime-r2.2-genetic-exchange"
MODE = "stable_compiled_species_semantics"

SPECIES_ORDER = (
    "discovery_search",
    "provider_api",
    "local_compute",
    "failure_recovery",
    "quality_validation",
)

SPECIES_LABELS = {
    "discovery_search": "Discovery/Search",
    "provider_api": "Provider/API",
    "local_compute": "Local Compute",
    "failure_recovery": "Failure Recovery",
    "quality_validation": "Quality/Validation",
}

PROFILE_DEFAULTS: dict[str, dict[str, float]] = {
    "discovery_search": {
        "strength": 0.18,
        "verification_weight": 0.8,
        "api_weight": 0.4,
        "local_weight": 0.3,
        "open_source_weight": 0.7,
        "novelty_weight": 4.2,
        "reliability_weight": 1.0,
        "failure_weight": 1.8,
        "recovery_weight": 1.0,
        "confidence_weight": 0.8,
        "evidence_weight": 0.7,
        "specialization_weight": 4.8,
        "diversity_weight": 3.0,
    },
    "provider_api": {
        "strength": 0.20,
        "verification_weight": 3.2,
        "api_weight": 5.0,
        "local_weight": 0.2,
        "open_source_weight": 0.8,
        "novelty_weight": 1.2,
        "reliability_weight": 3.2,
        "failure_weight": 3.2,
        "recovery_weight": 2.0,
        "confidence_weight": 2.4,
        "evidence_weight": 2.8,
        "specialization_weight": 5.0,
        "diversity_weight": 1.4,
    },
    "local_compute": {
        "strength": 0.20,
        "verification_weight": 1.8,
        "api_weight": 0.2,
        "local_weight": 5.2,
        "open_source_weight": 4.8,
        "novelty_weight": 1.3,
        "reliability_weight": 2.4,
        "failure_weight": 2.4,
        "recovery_weight": 1.8,
        "confidence_weight": 1.7,
        "evidence_weight": 1.6,
        "specialization_weight": 5.0,
        "diversity_weight": 2.0,
    },
    "failure_recovery": {
        "strength": 0.22,
        "verification_weight": 0.9,
        "api_weight": 0.6,
        "local_weight": 0.5,
        "open_source_weight": 0.5,
        "novelty_weight": 0.8,
        "reliability_weight": 2.2,
        "failure_weight": 5.0,
        "recovery_weight": 5.4,
        "confidence_weight": 1.3,
        "evidence_weight": 2.0,
        "specialization_weight": 5.5,
        "diversity_weight": 0.8,
    },
    "quality_validation": {
        "strength": 0.20,
        "verification_weight": 5.0,
        "api_weight": 0.5,
        "local_weight": 0.3,
        "open_source_weight": 0.7,
        "novelty_weight": 0.5,
        "reliability_weight": 3.0,
        "failure_weight": 2.8,
        "recovery_weight": 1.4,
        "confidence_weight": 4.5,
        "evidence_weight": 5.2,
        "specialization_weight": 5.2,
        "diversity_weight": 1.0,
    },
}

PROFILE_BOUNDS = {
    "strength": (0.0, 0.65),
    "verification_weight": (-2.0, 10.0),
    "api_weight": (-2.0, 10.0),
    "local_weight": (-2.0, 10.0),
    "open_source_weight": (-2.0, 10.0),
    "novelty_weight": (-2.0, 10.0),
    "reliability_weight": (-2.0, 10.0),
    "failure_weight": (0.0, 12.0),
    "recovery_weight": (-2.0, 10.0),
    "confidence_weight": (-2.0, 10.0),
    "evidence_weight": (-2.0, 10.0),
    "specialization_weight": (0.0, 12.0),
    "diversity_weight": (-2.0, 8.0),
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def normalize_species_id(value: Any) -> str:
    text = str(value or "").strip().casefold()
    return text if text in SPECIES_ORDER else "discovery_search"


def normalize_species_profile(species_id: str, value: dict[str, Any] | None = None) -> dict[str, float]:
    species_id = normalize_species_id(species_id)
    profile = dict(PROFILE_DEFAULTS[species_id])
    if isinstance(value, dict):
        for key in profile:
            if key in value:
                try:
                    profile[key] = float(value[key])
                except Exception:
                    pass
    for key, bounds in PROFILE_BOUNDS.items():
        profile[key] = _clamp(profile.get(key, PROFILE_DEFAULTS[species_id][key]), bounds[0], bounds[1])
    return profile


def species_profile_fingerprint(species_id: str, value: dict[str, Any] | None = None) -> str:
    raw = json.dumps(
        {"species_id": normalize_species_id(species_id), "profile": normalize_species_profile(species_id, value)},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


def _signals(resource: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, float]:
    context = context or {}
    verification = str(resource.get("verification_status") or "").strip().casefold()
    verified = 1.0 if verification == "verified" else 0.0
    api = 1.0 if int(resource.get("api_available") or 0) else 0.0
    local = 1.0 if int(resource.get("local_capable") or 0) else 0.0
    open_source = 1.0 if int(resource.get("open_source") or 0) else 0.0
    use_count = max(0, int(resource.get("use_count") or context.get("use_count") or 0))
    if "novelty_signal" in context:
        novelty = _clamp(float(context.get("novelty_signal") or 0.0), 0.0, 1.0)
    else:
        novelty = 1.0 / (1.0 + use_count)
    success = max(0, int(context.get("installer_successes") or 0))
    failed = max(0, int(context.get("installer_failures") or 0))
    if "reliability_signal" in context:
        reliability = _clamp(float(context.get("reliability_signal") or 0.0), 0.0, 1.0)
    else:
        reliability = (success + 1.0) / (success + failed + 2.0)
    failure = _clamp(float(context.get("failure_signal") or 0.0), 0.0, 1.0)
    recovery = _clamp(float(context.get("recovery_signal") or 0.0), 0.0, 1.0)
    confidence = _clamp(float(context.get("decision_confidence") or 0.0), 0.0, 1.0)
    evidence = _clamp(float(context.get("evidence_signal") or confidence), 0.0, 1.0)
    return {
        "verified": verified,
        "api": api,
        "local": local,
        "open_source": open_source,
        "novelty": novelty,
        "reliability": reliability,
        "failure": failure,
        "recovery": recovery,
        "confidence": confidence,
        "evidence": evidence,
    }


def route_species(resource: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    context = context or {}
    text = " ".join(
        _norm(resource.get(key))
        for key in ("name", "provider", "domain", "category", "free_type", "notes")
    )
    signals = _signals(resource, context)
    scores = {key: 0.0 for key in SPECIES_ORDER}
    reasons: dict[str, list[str]] = {key: [] for key in SPECIES_ORDER}

    def add(species: str, value: float, reason: str) -> None:
        scores[species] += float(value)
        reasons[species].append(reason)

    category = _norm(resource.get("category"))
    if any(token in text for token in ("search", "crawler", "discovery", "web", "index", "research", "source")):
        add("discovery_search", 5.0, "search_or_discovery_signal")
    if category in {"search", "web", "research", "crawler", "discovery"}:
        add("discovery_search", 4.0, "discovery_category")
    if signals["novelty"] >= 0.75:
        add("discovery_search", 1.6, "untried_resource")

    if signals["api"]:
        add("provider_api", 5.0, "api_available")
    if any(token in text for token in ("api", "provider", "token", "endpoint", "signup", "account", "groq", "cerebras", "together", "siliconflow")):
        add("provider_api", 4.0, "provider_or_api_signal")

    if signals["local"]:
        add("local_compute", 5.0, "local_capable")
    if signals["open_source"]:
        add("local_compute", 2.5, "open_source")
    if any(token in text for token in ("cuda", "gpu", "ollama", "local", "model", "torch", "whisper", "tts", "ffmpeg", "runtime")):
        add("local_compute", 4.0, "local_compute_signal")

    if signals["failure"] > 0.0 or int(context.get("matched_failure_cases") or 0) > 0:
        add("failure_recovery", 10.0 + 3.0 * signals["failure"], "active_failure_context")
    if signals["recovery"] > 0.0:
        add("failure_recovery", 3.0, "recovery_history")
    if any(token in text for token in ("error", "recovery", "repair", "retry", "fallback", "diagnostic", "resilience")):
        add("failure_recovery", 4.0, "recovery_signal")

    if signals["verified"]:
        add("quality_validation", 3.0, "verified_evidence")
    if signals["confidence"] >= 0.7:
        add("quality_validation", 2.0, "high_decision_confidence")
    if any(token in text for token in ("quality", "validation", "verify", "evidence", "audit", "test", "integrity", "license")):
        add("quality_validation", 5.0, "quality_or_validation_signal")

    if max(scores.values()) <= 0.0:
        add("discovery_search", 1.0, "default_exploration")

    ordered = sorted(scores.items(), key=lambda item: (-item[1], SPECIES_ORDER.index(item[0])))
    winner, winning_score = ordered[0]
    runner = ordered[1][1] if len(ordered) > 1 else 0.0
    total = sum(max(0.0, value) for value in scores.values())
    confidence = 0.45 if total <= 0 else _clamp(0.45 + 0.4 * winning_score / max(1.0, total) + 0.15 * max(0.0, winning_score - runner) / max(1.0, winning_score), 0.0, 1.0)
    return {
        "species_id": winner,
        "label": SPECIES_LABELS[winner],
        "confidence": round(confidence, 6),
        "scores": {key: round(value, 4) for key, value in scores.items()},
        "reasons": reasons[winner][:6],
        "revisable": True,
    }


def active_registry_path(root: Path | str) -> Path:
    return Path(root).resolve() / "data" / "free_resource_hunter" / "resource_species_active.json"


def load_active_species_registry(root: Path | str) -> dict[str, Any]:
    path = active_registry_path(root)
    if not path.is_file():
        return {
            "version": VERSION,
            "species": {
                species: {
                    "species_id": species,
                    "generation": 0,
                    "profile": normalize_species_profile(species, {"strength": 0.0}),
                    "source_sha256": "",
                }
                for species in SPECIES_ORDER
            },
        }
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        value = {}
    raw_species = value.get("species") if isinstance(value, dict) else {}
    result: dict[str, Any] = {"version": VERSION, "species": {}}
    for species in SPECIES_ORDER:
        row = raw_species.get(species) if isinstance(raw_species, dict) else {}
        result["species"][species] = {
            "species_id": species,
            "generation": max(0, int((row or {}).get("generation") or 0)),
            "profile": normalize_species_profile(species, (row or {}).get("profile") if isinstance((row or {}).get("profile"), dict) else None),
            "source_sha256": str((row or {}).get("source_sha256") or ""),
            "module_id": str((row or {}).get("module_id") or f"species-{species}-baseline"),
            "fitness": float((row or {}).get("fitness") or 0.0),
        }
    return result


def active_exchange_registry_path(root: Path | str) -> Path:
    return Path(root).resolve() / "data" / "free_resource_hunter" / "resource_genetic_exchange_active.json"


def load_active_exchange_registry(root: Path | str) -> dict[str, Any]:
    path = active_exchange_registry_path(root)
    if not path.is_file():
        return {"version": VERSION, "species": {}}
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        value = {}
    species = value.get("species") if isinstance(value, dict) and isinstance(value.get("species"), dict) else {}
    result: dict[str, Any] = {"version": str((value or {}).get("version") or VERSION), "species": {}}
    for raw_id, raw in species.items():
        species_id = normalize_species_id(raw_id)
        if not isinstance(raw, dict):
            continue
        profile = raw.get("profile") if isinstance(raw.get("profile"), dict) else None
        if not profile:
            continue
        result["species"][species_id] = {**raw, "profile": normalize_species_profile(species_id, profile)}
    return result


def load_active_species_profile(root: Path | str, species_id: str) -> dict[str, float]:
    species_id = normalize_species_id(species_id)
    registry = load_active_species_registry(root)
    row = (registry.get("species") or {}).get(species_id) or {}
    profile = normalize_species_profile(species_id, row.get("profile") if isinstance(row, dict) else None)
    exchange = load_active_exchange_registry(root)
    transfer = (exchange.get("species") or {}).get(species_id) or {}
    if isinstance(transfer, dict) and isinstance(transfer.get("profile"), dict):
        profile = normalize_species_profile(species_id, transfer["profile"])
    return profile


def apply_species_profile(
    adaptive_score: float,
    resource: dict[str, Any],
    context: dict[str, Any],
    *,
    species_id: str,
    profile: dict[str, Any] | None = None,
    specialization_confidence: float = 0.5,
) -> tuple[float, float]:
    species_id = normalize_species_id(species_id)
    p = normalize_species_profile(species_id, profile)
    sig = _signals(resource, context)
    specialization = _clamp(float(specialization_confidence), 0.0, 1.0)
    diversity = sig["novelty"] * (1.0 - 0.35 * sig["failure"])
    positive = (
        p["verification_weight"] * sig["verified"]
        + p["api_weight"] * sig["api"]
        + p["local_weight"] * sig["local"]
        + p["open_source_weight"] * sig["open_source"]
        + p["novelty_weight"] * sig["novelty"]
        + p["reliability_weight"] * (sig["reliability"] - 0.5) * 2.0
        + p["recovery_weight"] * sig["recovery"]
        + p["confidence_weight"] * (sig["confidence"] - 0.5) * 2.0
        + p["evidence_weight"] * (sig["evidence"] - 0.5) * 2.0
        + p["specialization_weight"] * specialization
        + p["diversity_weight"] * diversity
    )
    negative = p["failure_weight"] * sig["failure"]
    delta = (positive - negative) * p["strength"]
    # Keep one specialist from dominating the global rank on its own.
    delta = _clamp(delta, -12.0, 12.0)
    result = _clamp(float(adaptive_score) + delta, 0.0, 100.0)
    return result, result - float(adaptive_score)


__all__ = [
    "VERSION",
    "MODE",
    "SPECIES_ORDER",
    "SPECIES_LABELS",
    "PROFILE_DEFAULTS",
    "PROFILE_BOUNDS",
    "normalize_species_id",
    "normalize_species_profile",
    "species_profile_fingerprint",
    "route_species",
    "load_active_species_registry",
    "active_exchange_registry_path",
    "load_active_exchange_registry",
    "load_active_species_profile",
    "apply_species_profile",
]
