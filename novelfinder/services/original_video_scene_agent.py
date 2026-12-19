from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from novelfinder.services.multilingual_text_agent import interpret_text
from novelfinder.services.safe_io import atomic_write_json


SCENE_AGENT_VERSION = "1.0.0"


def _clean(value: Any, maximum: int = 420) -> str:
    return " ".join(str(value or "").split())[:maximum]


def _safe_video_id(value: Any) -> str:
    video_id = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", video_id):
        raise ValueError("ID de projeto inválido para o roteiro de cenas.")
    return video_id


def _title(result: dict[str, Any]) -> str:
    identification = dict(result.get("identification") or {})
    verification = dict(result.get("_verification") or {})
    candidate = dict(verification.get("top_candidate") or {})
    return interpret_text(
        identification.get("original_name")
        or identification.get("portuguese_name")
        or candidate.get("title")
        or "História original"
    ).text or "História original"


def backend_routes(vram_gb: float = 4.0) -> list[dict[str, Any]]:
    return [
        {"id": "wan_comfy_local", "kind": "local", "status": "ready" if vram_gb >= 8 else "hardware_pending", "reason": "Wan 2.2 5B exige cerca de 8 GB de VRAM com offload."},
        {"id": "vidu_api", "kind": "hosted", "status": "credential_pending", "reason": "API e callback suportados; requer chave do usuário."},
        {"id": "hailuo_api", "kind": "hosted", "status": "credential_pending", "reason": "MiniMax Hailuo; requer chave do usuário."},
        {"id": "kling_api", "kind": "hosted", "status": "credential_pending", "reason": "Fluxo multimodal; requer acesso de API autorizado."},
    ]


def build_scene_plan(*, video_id: str, result: dict[str, Any], scene_count: int = 6) -> dict[str, Any]:
    """Create a scene plan for original AI clips, never a copy of source footage."""
    selected_id = _safe_video_id(video_id)
    title = _title(result)
    evidence = [_clean(item, 220) for item in (result.get("observed_evidence") or []) if _clean(item)][:12]
    entities = [
        _clean(item, 100)
        for values in (result.get("entities") or {}).values()
        if isinstance(values, list)
        for item in values[:3]
        if _clean(item)
    ][:10]
    total = max(3, min(12, int(scene_count)))
    scenes: list[dict[str, Any]] = []
    for index in range(total):
        fact = evidence[index % len(evidence)] if evidence else "um momento narrativo original"
        focus = entities[index % len(entities)] if entities else "personagens ficcionais adultos"
        scenes.append({
            "scene_id": f"scene-{index + 1:02d}",
            "duration_seconds": 6,
            "purpose": ("abertura" if index == 0 else "desenvolvimento" if index < total - 1 else "encerramento"),
            "prompt": f"Original fictional cinematic scene inspired only by the verified premise of {title}: {fact}. Focus on {focus}. New character design, new environment, coherent lighting, camera movement, 16:9.",
            "negative_prompt": "copied movie scene, source footage, screenshot, real actor, celebrity, minor, watermark, logo, readable text, explicit sex, graphic gore",
            "continuity": {"visual_bible": title, "seed_group": "original-story-v1", "uses_source_frames": False},
        })
    return {
        "version": SCENE_AGENT_VERSION,
        "video_id": selected_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": "original_ai_scenes",
        "source_footage_reuse": False,
        "requires_rights_for_adaptation": True,
        "title_context": title,
        "scene_count": total,
        "scenes": scenes,
        "routes": backend_routes(),
        "execution": {"status": "PLANNED", "requires_backend_selection": True, "requires_explicit_run": True},
    }


def save_scene_plan(project_root: Path | str, *, video_id: str, result: dict[str, Any], scene_count: int = 6) -> dict[str, Any]:
    root = Path(project_root).resolve()
    selected_id = _safe_video_id(video_id)
    plan = build_scene_plan(video_id=selected_id, result=result, scene_count=scene_count)
    path = root / "data" / "analyses" / selected_id / "original_scene_plan.json"
    atomic_write_json(path, plan, indent=2)
    return {**plan, "path": str(path)}


def load_scene_plan(project_root: Path | str, video_id: str) -> dict[str, Any]:
    path = Path(project_root).resolve() / "data" / "analyses" / _safe_video_id(video_id) / "original_scene_plan.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return dict(value) if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}
