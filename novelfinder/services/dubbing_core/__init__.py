"""Minimal, dependency-light dubbing pipeline.

The package is intentionally orchestration-first: every expensive operation is
an injectable callable, while persistence, timing, retries and FFmpeg handling
live in one place.
"""
from .models import Segment, PipelineConfig, PipelineResult
from .pipeline import DubbingPipeline, CancellationToken, load_checkpoint, resumable_segments
from .adapters import transcribe_local, translate_local, synthesize_chatterbox, synthesize_edge
from .comparison import compare_outputs, media_fingerprint
from .gates import promotion_readiness

__all__ = ["Segment", "PipelineConfig", "PipelineResult", "DubbingPipeline", "CancellationToken", "load_checkpoint", "resumable_segments", "transcribe_local", "translate_local", "synthesize_chatterbox", "synthesize_edge", "compare_outputs", "media_fingerprint", "promotion_readiness"]
