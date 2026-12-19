from __future__ import annotations
from novelfinder.core.config import derive_project_root

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any
import json
import math


@dataclass(frozen=True)
class RuntimeCapability:
    local_image: bool
    local_video: bool
    local_analysis: bool
    comfyui_ready: bool
    ffmpeg_ready: bool
    cuda_ready: bool
    vram_gb: float
    ram_gb: float
    reasons: tuple[str, ...]


class VideoReimagineRuntimeAuthority:
    """Turns A1.13.14.2 probe evidence into conservative runtime routing hints.

    This module does not launch providers, download model weights, spend money,
    or stop NovelFinder services. The existing resource broker remains the
    authority for external resource admission.
    """

    def __init__(self, root: str | Path = derive_project_root()) -> None:
        self.root = Path(root)
        self.work = self.root / "data" / "work_control" / "a11314_reimagine"
        self.diag = self.root / "data" / "diagnostics" / "a11314_reimagine"

    @staticmethod
    def classify(report: dict[str, Any]) -> RuntimeCapability:
        hw = report.get("hardware", {})
        comfy = report.get("probes", {}).get("comfy", {})
        reimagine = report.get("probes", {}).get("reimagine", {})
        vram_gb = float(hw.get("best_vram_gb") or 0.0)
        ram_gb = float(hw.get("ram_gb") or 0.0)
        cuda_ready = bool(comfy.get("torch", {}).get("cuda_available"))
        comfy_ready = bool(
            comfy.get("folder_paths", {}).get("ok")
            and comfy.get("comfy", {}).get("ok")
            and comfy.get("model_management", {}).get("ok")
        )
        ffmpeg_ready = bool(report.get("ffmpeg", {}).get("available"))
        local_analysis = bool(reimagine.get("cv2", {}).get("ok") and reimagine.get("scenedetect", {}).get("ok"))
        reasons: list[str] = []
        if not cuda_ready:
            reasons.append("CUDA_NOT_READY")
        if not comfy_ready:
            reasons.append("COMFYUI_IMPORT_NOT_READY")
        if not ffmpeg_ready:
            reasons.append("FFMPEG_EXECUTABLE_NOT_READY")
        if vram_gb and vram_gb < 6:
            reasons.append("LOW_VRAM_FOR_HEAVY_GENERATION")
        local_image = comfy_ready and (cuda_ready or ram_gb >= 16)
        # Heavy video generation is deliberately conservative; broker may route remote.
        local_video = comfy_ready and cuda_ready and vram_gb >= 8
        return RuntimeCapability(
            local_image=local_image,
            local_video=local_video,
            local_analysis=local_analysis,
            comfyui_ready=comfy_ready,
            ffmpeg_ready=ffmpeg_ready,
            cuda_ready=cuda_ready,
            vram_gb=vram_gb,
            ram_gb=ram_gb,
            reasons=tuple(reasons),
        )

    def write_runtime_state(self, report: dict[str, Any]) -> Path:
        cap = self.classify(report)
        payload = {
            "schema": "novelfinder.video_reimagine.runtime_state.v1",
            "capability": asdict(cap),
            "routing": {
                "analysis": "local" if cap.local_analysis else "repair_required",
                "image_generation": "local_candidate" if cap.local_image else "broker_candidate",
                "video_generation": "local_candidate" if cap.local_video else "broker_candidate",
                "paid_automatic": False,
                "model_weight_autodownload": False,
            },
        }
        self.work.mkdir(parents=True, exist_ok=True)
        out = self.work / "runtime_state.json"
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(out)
        return out
