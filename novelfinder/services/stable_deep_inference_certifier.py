from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from novelfinder.services.stability_certification import record_runtime_evidence

VERSION = "1.0.1-stable-deep-inference-r1"


def _quality_ok(source: str, target: str, language: str) -> tuple[bool, list[str]]:
    from novelfinder.services.subtitle_quality import translation_quality_issues

    issues = translation_quality_issues(source, target, target_language=language, duration=4.0)
    clean = str(target or "").strip()
    punctuation_only = bool(clean) and not any(ch.isalnum() for ch in clean)
    return bool(clean and not issues and not punctuation_only), issues


def _translation_probe(source: str, target_language: str) -> dict[str, Any]:
    from novelfinder.services.local_translation import m2m100_status, translate_m2m100_batch

    status = m2m100_status()
    if not status.get("available"):
        return {"readiness": "not_tested", "reason": "m2m100_not_available"}
    old_hf = os.environ.get("HF_HUB_OFFLINE")
    old_tf = os.environ.get("TRANSFORMERS_OFFLINE")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    started = time.monotonic()
    try:
        output = translate_m2m100_batch([source], source_language="zh-CN", target_language=target_language)[0]
    except Exception as exc:
        return {
            "readiness": "blocked",
            "engine": "m2m100",
            "error": f"{type(exc).__name__}: {exc}"[:1000],
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
    finally:
        if old_hf is None: os.environ.pop("HF_HUB_OFFLINE", None)
        else: os.environ["HF_HUB_OFFLINE"] = old_hf
        if old_tf is None: os.environ.pop("TRANSFORMERS_OFFLINE", None)
        else: os.environ["TRANSFORMERS_OFFLINE"] = old_tf
    ok, issues = _quality_ok(source, output, target_language)
    return {
        "readiness": "functional" if ok else "blocked",
        "engine": "m2m100",
        "source_language": "zh-CN",
        "target_language": target_language,
        "sample_output": output,
        "quality_issues": issues,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "offline_mode": True,
    }


def collect_deep_inference_evidence(root: str | Path, *, record: bool = True) -> dict[str, Any]:
    project = Path(root).resolve()
    from novelfinder.services.system_doctor import run_system_doctor
    from novelfinder.services.neural_audio_bridge import voice_runtime_status

    doctor = run_system_doctor(project, profile="deep")
    checks = {str(x.get("name") or ""): x for x in doctor.get("checks") or [] if isinstance(x, dict)}
    whisper = dict(checks.get("whisper_inference") or {})
    whisper_row = {
        "readiness": str(whisper.get("readiness") or "not_tested"),
        "message": str(whisper.get("message") or ""),
        "elapsed_seconds": whisper.get("elapsed_seconds"),
        "downloads_attempted": bool(doctor.get("downloads_attempted")),
    }

    source = "\u4f60\u597d\uff0c\u4eca\u5929\u6211\u4eec\u4e00\u8d77\u53bb\u5b66\u6821\u3002"
    pt = _translation_probe(source, "pt-BR")
    en = _translation_probe(source, "en-US")

    voice = voice_runtime_status(project)
    ecapa = dict((voice.get("engines") or {}).get("speechbrain_ecapa") or {})
    ecapa_row = {
        "readiness": "functional" if ecapa.get("functional") else "not_tested",
        "installed": bool(ecapa.get("installed")),
        "available": bool(ecapa.get("available")),
        "functional": bool(ecapa.get("functional")),
        "reason": "speechbrain_ecapa_functional" if ecapa.get("functional") else "speechbrain_ecapa_not_available",
    }

    rows = {
        "whisper_inference": whisper_row,
        "translation_pt_inference": pt,
        "translation_en_inference": en,
        "ecapa_inference": ecapa_row,
    }
    if record:
        for key, row in rows.items():
            record_runtime_evidence(project, key, str(row.get("readiness") or "not_tested"), **{k: v for k, v in row.items() if k != "readiness"})
    return {
        "version": VERSION,
        "checks": rows,
        "downloads": 0,
        "uploads": 0,
        "all_available_functional": all(row.get("readiness") == "functional" for key, row in rows.items() if key != "ecapa_inference"),
    }


__all__ = ["collect_deep_inference_evidence"]
