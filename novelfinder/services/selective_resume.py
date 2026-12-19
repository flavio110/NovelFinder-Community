from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any, Iterable


SELECTIVE_RESUME_VERSION = "1.0.1-rc1-selective-resume-v1"


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _profile_signature(profile: dict[str, Any] | None) -> dict[str, str]:
    profile = dict(profile or {})
    return {
        "backend": str(profile.get("backend") or "").strip().casefold(),
        "voice": str(profile.get("voice") or "").strip(),
        "model": str(profile.get("model") or profile.get("model_path") or "").strip(),
        "speaker": str(profile.get("speaker") or profile.get("speaker_id") or "").strip(),
    }


def context_fingerprint(context: dict[str, Any]) -> str:
    digest = hashlib.sha256(_stable_json(context).encode("utf-8"))
    return digest.hexdigest()


def unit_signature(unit: dict[str, Any], context: dict[str, Any]) -> str:
    payload = {
        "version": SELECTIVE_RESUME_VERSION,
        "context": context_fingerprint(context),
        "segment_ids": [int(v) for v in (unit.get("segment_ids") or [])],
        "start": round(float(unit.get("start") or 0.0), 4),
        "end": round(float(unit.get("end") or 0.0), 4),
        "text": str(unit.get("text") or ""),
        "speaker": str(unit.get("speaker") or "").strip().casefold(),
        "preferred_gender": str(unit.get("preferred_gender") or "unknown").strip().casefold(),
        "profile": _profile_signature(unit.get("profile") or {}),
        "scene_type": str(unit.get("scene_type") or "other").strip().casefold(),
        "scene_rate_adjustment_percent": int(unit.get("scene_rate_adjustment_percent") or 0),
        "scene_pacing_strength": round(float(unit.get("scene_pacing_strength") or 1.0), 3),
    }
    if unit.get('_canonical_voice'):
        # Backend changes do not change identity; legacy signatures are byte-for-byte compatible.
        payload['profile'] = {'canonical': dict(unit['_canonical_voice'])}
    return hashlib.sha256(_stable_json(payload).encode("utf-8")).hexdigest()


def _valid_audio(path_value: Any) -> bool:
    if not path_value:
        return False
    try:
        return Path(str(path_value)).stat().st_size >= 100
    except OSError:
        return False


def _load_manifest(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def plan_selective_resume(
    units: Iterable[dict[str, Any]],
    *,
    manifest_path: Path,
    context: dict[str, Any],
) -> dict[str, Any]:
    """Classify dubbing units without synthesizing or touching cached audio.

    A unit is reusable only when its full content/timing/profile signature is
    unchanged and both the raw and fitted artifacts from the previous run still
    exist. Everything else is explicitly marked for regeneration.
    """

    previous = _load_manifest(manifest_path)
    current_context = context_fingerprint(context)
    previous_context = str(previous.get("context_fingerprint") or "")
    context_matches = bool(previous_context and previous_context == current_context)
    previous_entries = {
        str(item.get("signature") or ""): item
        for item in (previous.get("units") or [])
        if isinstance(item, dict) and item.get("signature")
    }

    pending: list[dict[str, Any]] = []
    reusable: dict[str, dict[str, Any]] = {}
    ordered_signatures: list[str] = []
    invalid_artifacts = 0

    for original in units:
        unit = dict(original)
        signature = unit_signature(unit, context)
        unit["_selective_signature"] = signature
        ordered_signatures.append(signature)
        prior = previous_entries.get(signature) if context_matches else None
        if prior and _valid_audio(prior.get("raw_path")) and _valid_audio(prior.get("fitted_path")):
            reused = {
                **unit,
                "raw_path": Path(str(prior["raw_path"])),
                "fitted_path": Path(str(prior["fitted_path"])),
                "actual_profile": dict(prior.get("actual_profile") or unit.get("profile") or {}),
                "effective_speech_rate": str(prior.get("effective_speech_rate") or ""),
                "target_seconds": float(prior.get("target_seconds") or max(0.4, float(unit.get("end") or 0) - float(unit.get("start") or 0))),
                "_selective_reused": True,
            }
            reusable[signature] = reused
        else:
            if prior:
                invalid_artifacts += 1
            unit["_selective_reused"] = False
            pending.append(unit)

    current_set = set(ordered_signatures)
    removed_count = sum(1 for key in previous_entries if key not in current_set)
    total = len(ordered_signatures)
    reused_count = len(reusable)
    changed_count = len(pending)
    return {
        "version": SELECTIVE_RESUME_VERSION,
        "manifest_path": str(manifest_path),
        "context_fingerprint": current_context,
        "previous_context_fingerprint": previous_context,
        "context_matches": context_matches,
        "total_units": total,
        "reused_count": reused_count,
        "changed_count": changed_count,
        "removed_count": removed_count,
        "invalid_artifacts": invalid_artifacts,
        "reuse_percent": round(reused_count * 100.0 / max(1, total), 2),
        "pending_units": pending,
        "reusable_by_signature": reusable,
        "ordered_signatures": ordered_signatures,
    }


def merge_selective_results(
    original_units: Iterable[dict[str, Any]],
    *,
    context: dict[str, Any],
    reusable_by_signature: dict[str, dict[str, Any]],
    regenerated_units: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    regenerated = {
        str(item.get("_selective_signature") or unit_signature(item, context)): dict(item)
        for item in regenerated_units
    }
    output: list[dict[str, Any]] = []
    for original in original_units:
        signature = str(original.get("_selective_signature") or unit_signature(original, context))
        item = regenerated.get(signature) or reusable_by_signature.get(signature)
        if item is None:
            raise RuntimeError(f"Resultado seletivo ausente para unidade {signature[:12]}.")
        output.append(dict(item))
    return output


def write_selective_manifest(
    path: Path,
    *,
    context: dict[str, Any],
    fitted_units: Iterable[dict[str, Any]],
    report: dict[str, Any] | None = None,
) -> Path:
    units: list[dict[str, Any]] = []
    for item in fitted_units:
        signature = str(item.get("_selective_signature") or unit_signature(item, context))
        fitted_path = Path(str(item.get("fitted_path") or item.get("audio_path") or ""))
        raw_value = item.get("raw_path") or fitted_path
        raw_path = Path(str(raw_value or ""))
        if not _valid_audio(fitted_path):
            continue
        if not _valid_audio(raw_path):
            raw_path = fitted_path
        units.append(
            {
                "signature": signature,
                "segment_ids": [int(v) for v in (item.get("segment_ids") or [])],
                "start": float(item.get("start") or 0.0),
                "end": float(item.get("end") or 0.0),
                "text": str(item.get("text") or ""),
                "speaker": str(item.get("speaker") or ""),
                "profile": dict(item.get("profile") or item.get("actual_profile") or {}),
                "scene_type": str(item.get("scene_type") or "other"),
                "scene_rate_adjustment_percent": int(item.get("scene_rate_adjustment_percent") or 0),
                "scene_pacing_strength": float(item.get("scene_pacing_strength") or 1.0),
                "raw_path": str(raw_path),
                "fitted_path": str(fitted_path),
                "actual_profile": dict(item.get("actual_profile") or item.get("profile") or {}),
                "effective_speech_rate": str(item.get("effective_speech_rate") or ""),
                "target_seconds": float(item.get("target_seconds") or 0.0),
            }
        )
    payload = {
        "version": SELECTIVE_RESUME_VERSION,
        "context_fingerprint": context_fingerprint(context),
        "context": context,
        "unit_count": len(units),
        "units": units,
        "artifact_layout": "fitted_cache_single_artifact_allowed",
        "last_report": {
            key: value
            for key, value in {
                **dict(report or {}),
                "manifested_units": len(units),
            }.items()
            if key in {
                "total_units", "manifested_units", "reused_count", "changed_count",
                "removed_count", "invalid_artifacts", "reuse_percent", "reused_units",
                "regenerated_units", "backend_fallback_units", "excluded_fallback_unit_count",
                "excluded_fallback_unit_ids", "excluded_fallback_units",
            }
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\n",
        prefix=path.name + ".tmp_",
        suffix=".json",
        dir=path.parent,
        delete=False,
    ) as stream:
        temporary = Path(stream.name)
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    try:
        for attempt, delay in enumerate((0.0, 0.04, 0.10, 0.20)):
            if delay:
                time.sleep(delay)
            try:
                os.replace(temporary, path)
                break
            except OSError as error:
                locked = (
                    isinstance(error, PermissionError)
                    or getattr(error, "winerror", None) in {5, 32, 33}
                )
                if not locked or attempt == 3:
                    raise
    finally:
        temporary.unlink(missing_ok=True)
    return path


def deterministic_selective_resume_probe(workspace: Path) -> dict[str, Any]:
    """Offline proof that changing two units does not invalidate the others."""
    workspace.mkdir(parents=True, exist_ok=True)
    cache = workspace / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    context = {
        "target_language": "pt-BR",
        "speech_rate": "+0%",
        "lip_sync_mode": "precise",
        "voice_quality_mode": "natural",
    }
    units = [
        {
            "segment_ids": [index],
            "start": float(index),
            "end": float(index) + 0.8,
            "text": f"linha {index}",
            "speaker": f"personagem-{index % 2}",
            "profile": {"backend": "edge", "voice": f"voice-{index % 2}"},
        }
        for index in range(1, 11)
    ]
    fitted: list[dict[str, Any]] = []
    for unit in units:
        signature = unit_signature(unit, context)
        raw = cache / f"{signature[:12]}.raw.wav"
        fit = cache / f"{signature[:12]}.fit.wav"
        raw.write_bytes(b"R" * 160)
        fit.write_bytes(b"F" * 160)
        fitted.append({
            **unit,
            "_selective_signature": signature,
            "raw_path": raw,
            "fitted_path": fit,
            "actual_profile": unit["profile"],
            "target_seconds": 0.8,
        })
    manifest = workspace / "resume.json"
    write_selective_manifest(manifest, context=context, fitted_units=fitted)

    changed = [dict(item) for item in units]
    changed[2]["text"] = "linha 3 corrigida"
    changed[7]["text"] = "linha 8 corrigida"
    plan = plan_selective_resume(changed, manifest_path=manifest, context=context)
    return {
        "readiness": "functional" if plan["reused_count"] == 8 and plan["changed_count"] == 2 else "blocked",
        "total_units": plan["total_units"],
        "reused_count": plan["reused_count"],
        "changed_count": plan["changed_count"],
        "reuse_percent": plan["reuse_percent"],
        "network_calls": 0,
        "model_downloads": 0,
        "audio_generated": 0,
    }
