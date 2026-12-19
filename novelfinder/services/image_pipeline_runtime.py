"""Reusable local diffusion pipelines with serialized inference and bounded caching."""
from __future__ import annotations

from functools import wraps
import gc
from pathlib import Path
import threading
import time
from typing import Any, Callable, TypeVar

_T = TypeVar("_T")
_GENERATION_LOCK = threading.RLock()
_PIPELINE: Any | None = None
_PIPELINE_KEY: tuple[Any, ...] | None = None
_PIPELINE_LOAD_SECONDS = 0.0


def serialized_image_generation(function: Callable[..., _T]) -> Callable[..., _T]:
    """Serialize model loads and inference so a 4 GB GPU is not oversubscribed."""
    @wraps(function)
    def wrapped(*args: Any, **kwargs: Any) -> _T:
        with _GENERATION_LOCK:
            return function(*args, **kwargs)
    return wrapped


def _model_stamp(model: Path) -> tuple[Any, ...]:
    marker = model if model.is_file() else model / "model_index.json"
    try:
        stat = marker.stat()
        return (str(model.resolve()), stat.st_size, stat.st_mtime_ns)
    except OSError:
        stat = model.stat()
        return (str(model.resolve()), stat.st_size, stat.st_mtime_ns)


def get_local_image_pipeline(
    model_path: str | Path,
    *,
    checkpoint_model: bool | None = None,
    tiny_model: bool | None = None,
) -> tuple[Any, bool, float]:
    """Return (pipeline, cache_hit, load_seconds) for one local model.

    Only one model stays resident. Switching models releases the prior pipeline
    before loading the next one. CUDA checkpoints use FP16 when the GPU supports
    it; the VAE remains FP32, with sequential offload for low-VRAM devices.
    """
    global _PIPELINE, _PIPELINE_KEY, _PIPELINE_LOAD_SECONDS

    model = Path(model_path).expanduser().resolve()
    if not model.exists():
        raise FileNotFoundError(f"IMAGE_MODEL_NOT_FOUND:{model}")
    is_checkpoint = model.is_file() and model.suffix.casefold() == ".safetensors"
    if checkpoint_model is not None:
        is_checkpoint = bool(checkpoint_model)
    is_tiny = (model.name.casefold() == "tiny-sd") if tiny_model is None else bool(tiny_model)

    import torch

    device = "cuda" if torch.cuda.is_available() else "cpu"
    supports_fp16 = False
    if device == "cuda":
        try:
            supports_fp16 = torch.cuda.get_device_capability(0) >= (5, 3)
        except Exception:
            supports_fp16 = False
    dtype = torch.float16 if supports_fp16 and not is_tiny else torch.float32
    offload_mode = "none"
    if is_checkpoint and device == "cuda":
        try:
            free_vram_bytes, _ = torch.cuda.mem_get_info(0)
        except Exception:
            free_vram_bytes = 0
        offload_mode = "model" if free_vram_bytes >= 6 * 1024**3 else "sequential"
    key = (*_model_stamp(model), device, str(dtype), is_checkpoint, is_tiny, offload_mode)
    if key == _PIPELINE_KEY and _PIPELINE is not None:
        return _PIPELINE, True, 0.0

    previous = _PIPELINE
    _PIPELINE = None
    _PIPELINE_KEY = None
    if previous is not None:
        del previous
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    started = time.perf_counter()
    if is_checkpoint:
        from diffusers import (
            AutoencoderKL,
            DPMSolverMultistepScheduler,
            StableDiffusionPipeline,
        )

        model_config = model.parent
        vae_path = model_config / "vae"
        if not vae_path.is_dir():
            raise FileNotFoundError(f"IMAGE_MODEL_VAE_CONFIG_NOT_FOUND:{vae_path}")
        vae = AutoencoderKL.from_pretrained(
            vae_path,
            local_files_only=True,
            torch_dtype=torch.float32,
            use_safetensors=True,
        )
        pipeline = StableDiffusionPipeline.from_single_file(
            model,
            config=str(model_config),
            local_files_only=True,
            torch_dtype=dtype,
            vae=vae,
        )
        pipeline.scheduler = DPMSolverMultistepScheduler.from_config(
            pipeline.scheduler.config,
            algorithm_type="dpmsolver++",
            use_karras_sigmas=True,
        )
        pipeline.vae.to(dtype=torch.float32)
        if device == "cuda":
            if offload_mode == "model":
                # Keep FP16 weights and move whole components per phase.
                pipeline.enable_model_cpu_offload()
            else:
                # Low-free-VRAM fallback: slower, but less likely to exhaust the GPU.
                pipeline.enable_sequential_cpu_offload()
        else:
            pipeline.to("cpu")
    else:
        from diffusers import AutoPipelineForText2Image

        pipeline = AutoPipelineForText2Image.from_pretrained(
            model,
            local_files_only=True,
            torch_dtype=dtype,
        )
        pipeline.to(device)
        if device == "cuda" and hasattr(pipeline, "enable_attention_slicing"):
            pipeline.enable_attention_slicing("max")

    _PIPELINE = pipeline
    _PIPELINE_KEY = key
    _PIPELINE_LOAD_SECONDS = time.perf_counter() - started
    return pipeline, False, _PIPELINE_LOAD_SECONDS
