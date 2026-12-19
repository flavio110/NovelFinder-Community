from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import os
import sys
from pathlib import Path
import subprocess
from typing import Any


CINEMATIC_AUDIO_VERSION = "1.0.0-hf2"


def _ffmpeg_timeout() -> float:
    """Mesma convenção de dubbing_core/ffmpeg.py: teto generoso e configurável."""
    try:
        value = float(os.getenv("NOVELFINDER_FFMPEG_TIMEOUT_SECONDS", "3600"))
    except ValueError:
        value = 3600.0
    return value if value > 0 else 3600.0


def _run_ffmpeg_bounded(command: list[str], *, target: Path) -> bool:
    """Run ffmpeg com timeout; no estouro o run mata o processo, o alvo parcial é apagado e retorna False."""
    timeout = _ffmpeg_timeout()
    try:
        result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace",
                                timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        try:
            if target.exists():
                target.unlink()  # parcial truncado não pode passar no gate de 1024 bytes
        except OSError:
            pass
        print(f"cinematic_audio: ffmpeg excedeu {int(timeout)} s ({target.name}); fallback desativado",
              file=sys.stderr, flush=True)
        return False
    try:
        size = target.stat().st_size if result.returncode == 0 else 0
    except OSError:
        size = 0
    return size > 1024



def discover_cinematic_stems(output_dir: Path | str) -> dict[str, Path]:
    root = Path(output_dir)
    aliases = {
        "dialogue": ("dialogue", "vocals", "voice"),
        "music": ("music", "instrumental"),
        "effects": ("effects", "sfx", "other"),
        "background": ("background", "no_dialogue", "accompaniment"),
    }
    found: dict[str, Path] = {}
    for role, names in aliases.items():
        candidates = [path for path in root.rglob("*") if path.is_file() and path.suffix.casefold() in {".wav", ".flac", ".m4a"} and any(name in path.stem.casefold() for name in names)]
        if candidates:
            found[role] = max(candidates, key=lambda path: path.stat().st_size)
    return found


def dialogue_leakage_action(leakage_score: float) -> str:
    value = max(0.0, min(1.0, float(leakage_score)))
    return "localized_repair" if value >= 0.45 else "review" if value >= 0.2 else "accept"


def build_leakage_repair_windows(scenes: list[dict[str, Any]], *, threshold: float = 0.5) -> list[dict[str, float]]:
    return [
        {"start": max(0.0, float(item.get("start") or 0.0)), "end": max(0.0, float(item.get("end") or 0.0))}
        for item in scenes
        if float(item.get("dialogue_leakage") or 0.0) >= float(threshold)
    ]


def adaptive_scene_repair_plan(scenes: list[dict[str, Any]]) -> dict[str, Any]:
    windows = build_leakage_repair_windows(scenes)
    return {"version": CINEMATIC_AUDIO_VERSION, "windows": windows, "full_reseparation": False, "blocking": False}


def build_cinematic_mix_plan(stems: dict[str, Path]) -> dict[str, Any]:
    background = stems.get("background") or stems.get("music") or stems.get("effects")
    return {"version": CINEMATIC_AUDIO_VERSION, "background_path": str(background or ""), "stems": {key: str(path) for key, path in stems.items()}, "dialogue_suppressed": bool(background)}


def _fallback_mid_side(source: Path, target: Path, ffmpeg_path: Path | str) -> bool:
    command = [str(ffmpeg_path), "-y", "-i", str(source), "-af", "pan=stereo|c0=c0-c1|c1=c1-c0", "-c:a", "pcm_s16le", str(target)]
    return _run_ffmpeg_bounded(command, target=target)


def _mix_stems(stems: list[Path], target: Path, ffmpeg_path: Path | str) -> bool:
    if not stems:
        return False
    command = [str(ffmpeg_path), "-y"]
    for stem in stems:
        command.extend(["-i", str(stem)])
    command.extend(["-filter_complex", f"amix=inputs={len(stems)}:normalize=0", "-c:a", "pcm_s16le", str(target)])
    return _run_ffmpeg_bounded(command, target=target)


def prepare_cinematic_background(
    *,
    source_path: Path | str,
    output_dir: Path | str,
    ffmpeg_path: Path | str | None = None,
) -> dict[str, Any]:
    """Expose a safe fallback when no verified separator is installed.

    The function deliberately does not pretend that center-channel removal is
    reliable dialogue separation. The normal mixer will preserve the original
    track at its configured volume instead of spending hours on an unavailable
    neural model or producing damaged background audio.
    """

    source = Path(source_path)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    stems = discover_cinematic_stems(destination)
    plan = build_cinematic_mix_plan(stems)
    if plan["background_path"]:
        return {
            **plan,
            "status": "existing_verified_stem",
            "source_exists": source.is_file(),
            "ffmpeg_available": bool(ffmpeg_path and Path(ffmpeg_path).is_file()),
            "reason": "reused an existing local stem",
            "blocking": False,
        }
    return {
        "version": CINEMATIC_AUDIO_VERSION,
        "status": "fallback_original_mix",
        "source_exists": source.is_file(),
        "ffmpeg_available": bool(ffmpeg_path and Path(ffmpeg_path).is_file()),
        "background_path": "",
        "dialogue_suppressed": False,
        "reason": "no verified local source-separation engine is active",
        "blocking": False,
    }
