from __future__ import annotations
from novelfinder.core.config import derive_project_root

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Iterable
import hashlib
import json
import math
import time


@dataclass(frozen=True)
class ReimagineScore:
    semantic_utility: float
    visual_novelty: float
    dialogue_novelty: float
    rights_confidence: float
    technical_quality: float

    @property
    def total(self) -> float:
        vals = [
            self.semantic_utility,
            self.visual_novelty,
            self.dialogue_novelty,
            self.rights_confidence,
            self.technical_quality,
        ]
        vals = [max(0.0, min(1.0, float(v))) for v in vals]
        # Geometric mean penalizes any weak dimension instead of hiding it in an average.
        eps = 1e-9
        return math.exp(sum(math.log(max(eps, v)) for v in vals) / len(vals))


class VideoReimagineOrchestrator:
    """Policy-first orchestration shell for idea-to-original video generation.

    This module deliberately does not download models or mutate provider credentials.
    External runtimes are discovered by the NovelFinder resource broker and invoked
    only after capability, license, cost and resource gates pass.
    """

    def __init__(self, root: str | Path = derive_project_root()) -> None:
        self.root = Path(root)
        self.state_dir = self.root / "data" / "work_control" / "a11314_reimagine"
        self.diag_dir = self.root / "data" / "diagnostics" / "a11314_reimagine"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.diag_dir.mkdir(parents=True, exist_ok=True)
        self.policy_path = self.state_dir / "reimagine_policy.json"

    @staticmethod
    def sha256_file(path: str | Path) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def load_policy(self) -> dict[str, Any]:
        if not self.policy_path.exists():
            raise FileNotFoundError(self.policy_path)
        return json.loads(self.policy_path.read_text(encoding="utf-8"))

    def build_job(self, source_video: str | Path, *, target_language: str = "pt-BR") -> dict[str, Any]:
        source_video = Path(source_video)
        if not source_video.is_file():
            raise FileNotFoundError(source_video)
        return {
            "schema": "novelfinder.video_reimagine.job.v1",
            "created_unix": time.time(),
            "source": {
                "path": str(source_video),
                "sha256": self.sha256_file(source_video),
            },
            "target_language": target_language,
            "stages": [
                "ingest",
                "scene_analysis",
                "speech_transcription",
                "high_level_idea_extraction",
                "protected_expression_filter",
                "new_script",
                "new_storyboard",
                "asset_generation",
                "video_generation_or_animation",
                "translation",
                "dubbing",
                "lip_sync_optional",
                "subtitle",
                "mix_master",
                "originality_gate",
                "rights_report",
                "export",
            ],
        }

    def rank_candidate(self, score: ReimagineScore) -> dict[str, Any]:
        return {"score": asdict(score), "total": score.total, "pass": score.total >= 0.72}

    def write_manifest(self, name: str, payload: dict[str, Any]) -> Path:
        safe = "".join(c for c in name if c.isalnum() or c in "-_" ) or "job"
        out = self.diag_dir / f"{safe}.json"
        tmp = out.with_suffix(out.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(out)
        return out


def originality_gate(
    *,
    frame_similarity: Iterable[float],
    dialogue_similarity: float,
    exact_shot_reuse_fraction: float,
    policy: dict[str, Any],
) -> dict[str, Any]:
    gate = policy["originality_gate"]
    frame_max = max(list(frame_similarity) or [0.0])
    reasons: list[str] = []
    if frame_max > float(gate["frame_perceptual_similarity_max"]):
        reasons.append("FRAME_SIMILARITY_TOO_HIGH")
    if dialogue_similarity > float(gate["dialogue_lexical_similarity_max"]):
        reasons.append("DIALOGUE_SIMILARITY_TOO_HIGH")
    if exact_shot_reuse_fraction > float(gate["storyboard_exact_shot_reuse_max"]):
        reasons.append("SHOT_SEQUENCE_TOO_CLOSE")
    return {"pass": not reasons, "reasons": reasons, "frame_similarity_max": frame_max}
