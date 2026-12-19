"""Compatibility aliases for app.py (1.0.1 Stable) over the 1.0.2-dev contracts.

app.py expects VideoInfo/FrameEvidence/PipelineOptions/PipelineArtifacts;
novelfinder.core.contracts defines the same shapes under a *Contract suffix.
Re-export by alias instead of duplicating the dataclasses.
"""
from __future__ import annotations

from novelfinder.core.contracts import (
    FrameEvidenceContract as FrameEvidence,
    PipelineArtifactsContract as PipelineArtifacts,
    PipelineOptionsContract as PipelineOptions,
    VideoContract as VideoInfo,
)

__all__ = ["FrameEvidence", "PipelineArtifacts", "PipelineOptions", "VideoInfo"]
