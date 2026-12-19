"""Create fresh AI thumbnail candidates from verified story context.

Cover generation is local-only and never downloads a model. The UI can install
one pinned photoreal checkpoint only after an explicit user click. No model or
engine missing is reported honestly instead of faking a cover.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path
from typing import Any

from novelfinder.services.safe_io import atomic_replace_file, atomic_write_json

CREATIVE_COVER_AGENT_VERSION = "1.0.2-dev-cover-10"
PHOTOREAL_MODEL_ID = "SG161222/Realistic_Vision_V5.1_noVAE"
PHOTOREAL_MODEL_REVISION = "305469dfd7d7410cff6299d34727e237374b5f36"
PHOTOREAL_MODEL_FILENAME = "Realistic_Vision_V5.1_fp16-no-ema.safetensors"

_STYLE_PROMPTS = {
    "cinematic": "Photoreal live-action Chinese fantasy drama still, real actors, cinematic color grading. Story:",
    "sensual_adult": (
        "Photoreal live-action portrait. Clearly adult (25+), tasteful and non-explicit. Story:"
    ),
    "horror_blood": "Photoreal live-action horror film still. Tense fictional adult story:",
}
_STYLE_COMPOSITIONS = {
    "cinematic": (
        "One adult hero, waist-up on the right, one face, detailed robes, dramatic cinema light, sharp focus, "
        "two-world background, clear left title space, no text."
    ),
    "sensual_adult": (
        "One natural face, elegant wardrobe, soft cinema light, crisp focus, no real person, no nudity, no text."
    ),
    "horror_blood": (
        "One lead, waist-up, one face, ominous setting, dramatic light, controlled blood, crisp focus, no text."
    ),
}
_NEGATIVE_PROMPTS = {
    "sensual_adult": (
        "minor, child, teenager, young-looking, real person, celebrity, deepfake, "
        "nudity, explicit sex, violence, coercion"
    ),
    "_default": (
        "anime, cartoon, illustration, painting, concept art, low-poly, glossy 3d render, waxy skin, plastic skin, "
        "distant person, tiny subject, empty landscape, multiple people, multiple heads, second face, duplicate face, "
        "overlapping face, extra eyes, blurry, low detail, bad anatomy, deformed face, extra limbs, text, watermark, logo"
    ),
}
_CANDIDATE_COUNT = 3
_WIDTH, _HEIGHT = 1280, 720  # YouTube thumbnail aspect ratio
_GENERATION_WIDTH, _GENERATION_HEIGHT = 768, 432


def discover_local_cover_models(project_root: Path | str, maximum: int = 12) -> list[str]:
    root = Path(project_root)
    bases = [root / "models", root / "data" / "models", root / "data" / "creative_cover_agent" / "models",
             root / "data" / "adult_creative_studio" / "models"]
    discovered: list[str] = []
    for base in bases:
        if not base.is_dir():
            continue
        for marker in base.glob("**/model_index.json"):
            try:
                depth = len(marker.relative_to(base).parts)
            except ValueError:
                continue
            if depth > 5:
                continue
            candidate = str(marker.parent.resolve())
            if candidate not in discovered:
                discovered.append(candidate)
            if len(discovered) >= max(1, int(maximum)):
                return discovered
    return discovered


def _configured_model_path(root: Path) -> str:
    for env_name in ("NOVELFINDER_COVER_IMAGE_MODEL", "NOVELFINDER_ADULT_IMAGE_MODEL"):
        value = str(os.environ.get(env_name) or "").strip()
        if value:
            return value
    settings_path = root / "data" / "creative_cover_agent" / "settings.json"
    try:
        payload = json.loads(settings_path.read_text(encoding="utf-8"))
        configured = str(payload.get("image_model_path") or "").strip()
        if configured:
            return configured
    except (OSError, ValueError, TypeError):
        pass
    discovered = discover_local_cover_models(root, maximum=1)
    return discovered[0] if discovered else ""


def install_recommended_photoreal_model(project_root: Path | str) -> Path:
    """Install a pinned, fp16 photoreal checkpoint and its small local configs on demand."""
    root = Path(project_root).resolve()
    model_dir = root / "data" / "creative_cover_agent" / "models" / "realistic_vision_v5_1"
    checkpoint = model_dir / PHOTOREAL_MODEL_FILENAME
    config_files = (
        "model_index.json",
        "scheduler/scheduler_config.json",
        "text_encoder/config.json",
        "tokenizer/merges.txt",
        "tokenizer/special_tokens_map.json",
        "tokenizer/tokenizer_config.json",
        "tokenizer/vocab.json",
        "unet/config.json",
        "vae/config.json",
        "vae/diffusion_pytorch_model.safetensors",
    )
    required = [checkpoint, *(model_dir / name for name in config_files)]
    if all(path.is_file() for path in required):
        settings_path = root / "data" / "creative_cover_agent" / "settings.json"
        atomic_write_json(settings_path, {
            "version": CREATIVE_COVER_AGENT_VERSION,
            "image_model_path": str(checkpoint.resolve()),
            "model_id": PHOTOREAL_MODEL_ID,
            "revision": PHOTOREAL_MODEL_REVISION,
            "local_files_only": True,
        }, indent=2)
        return checkpoint

    free_bytes = shutil.disk_usage(root).free
    if free_bytes < 3 * 1024**3:
        raise RuntimeError("São necessários pelo menos 3 GB livres para instalar o modelo fotográfico.")
    try:
        from huggingface_hub import hf_hub_download
    except Exception as exc:
        raise RuntimeError("huggingface_hub não está instalado neste ambiente.") from exc

    model_dir.mkdir(parents=True, exist_ok=True)
    for filename in config_files:
        hf_hub_download(
            repo_id=PHOTOREAL_MODEL_ID,
            filename=filename,
            revision=PHOTOREAL_MODEL_REVISION,
            local_dir=str(model_dir),
        )
    hf_hub_download(
        repo_id=PHOTOREAL_MODEL_ID,
        filename=PHOTOREAL_MODEL_FILENAME,
        revision=PHOTOREAL_MODEL_REVISION,
        local_dir=str(model_dir),
    )
    if not all(path.is_file() for path in required):
        raise RuntimeError("O download terminou, mas faltam arquivos do modelo; ele não foi ativado.")
    settings_path = root / "data" / "creative_cover_agent" / "settings.json"
    atomic_write_json(settings_path, {
        "version": CREATIVE_COVER_AGENT_VERSION,
        "image_model_path": str(checkpoint.resolve()),
        "model_id": PHOTOREAL_MODEL_ID,
        "revision": PHOTOREAL_MODEL_REVISION,
        "local_files_only": True,
    }, indent=2)
    return checkpoint


def cover_backend_status(project_root: Path | str) -> dict[str, Any]:
    root = Path(project_root).resolve()
    model_value = _configured_model_path(root)
    model = Path(model_value) if model_value else None
    checkpoint_ready = bool(
        model is not None and model.is_file() and model.suffix.casefold() == ".safetensors"
        and (model.parent / "model_index.json").is_file()
        and (model.parent / "vae" / "diffusion_pytorch_model.safetensors").is_file()
    )
    diffusers_ready = bool(
        model is not None and model.is_dir() and (model / "model_index.json").is_file()
        and any((model / "unet" / name).is_file() for name in (
            "diffusion_pytorch_model.safetensors", "diffusion_pytorch_model.bin",
        ))
    )
    ready = bool(
        importlib.util.find_spec("diffusers") and importlib.util.find_spec("torch")
        and (checkpoint_ready or diffusers_ready)
    )
    return {
        "version": CREATIVE_COVER_AGENT_VERSION, "ready": ready, "engine": "diffusers_local",
        "model_path": str(model) if model is not None else "", "local_files_only": True,
        "model_download": False, "model_install_available": True,
    }


def image_backend_status(project_root: Path | str) -> dict[str, Any]:
    return cover_backend_status(project_root)


def _prompt_subject(result: dict[str, Any], locale: str) -> str:
    """Return compact curated story context; CLIP-based image models have a 77-token limit."""
    context = dict(result.get("youtube_cover_context") or {})
    title = str(context.get("title_en") or context.get("title") or context.get("source_title") or "").strip()
    facts = list(context.get("story_context_en") or context.get("story_context") or [])
    details = next((str(item).strip() for item in facts if str(item).strip()), "")
    parts = [title[:72], details[:90]] if title else [details[:90]]
    subject = ". ".join(part for part in parts if part)
    return subject[:165] or "a Chinese fantasy adventure with a determined adult hero"


def _tokenizer_limit(tokenizer: Any) -> int:
    limit = int(getattr(tokenizer, "model_max_length", 77) or 77)
    return 77 if limit > 1024 else limit


def _token_count(tokenizer: Any, text: str) -> int:
    return len(tokenizer.tokenize(text)) + int(tokenizer.num_special_tokens_to_add(pair=False))


def _fit_prompt_to_tokenizer(*, style: str, subject: str, tokenizer: Any) -> str:
    prefix = _STYLE_PROMPTS[style]
    composition = _STYLE_COMPOSITIONS[style]
    limit = _tokenizer_limit(tokenizer)

    def render(story: str) -> str:
        return f"{prefix} {story}. {composition}" if story else f"{prefix} {composition}"

    story_parts = subject.split()
    fitted_subject = subject
    candidate = render(fitted_subject)
    while _token_count(tokenizer, candidate) > limit and story_parts:
        story_parts.pop()
        fitted_subject = " ".join(story_parts)
        candidate = render(fitted_subject)
    return candidate


def _fit_negative_prompt_to_tokenizer(prompt: str, tokenizer: Any) -> str:
    limit = _tokenizer_limit(tokenizer)
    words = prompt.split()
    while words and _token_count(tokenizer, " ".join(words)) > limit:
        words.pop()
    return " ".join(words)


def _image_has_visible_detail(image: Any) -> bool:
    try:
        extrema = image.convert("RGB").getextrema()
        return len(extrema) == 3 and any(high - low >= 8 for low, high in extrema) and any(
            high >= 12 for _, high in extrema
        )
    except Exception:
        return False


def _seed_for(*, subject: str, style: str, locale: str, offset: int) -> int:
    digest = hashlib.sha256(f"{subject}|{style}|{locale}".encode("utf-8")).hexdigest()
    return (int(digest[:8], 16) + offset) % (2 ** 31)


def generate_local_covers(
    *, project_root: Path | str, output_dir: Path | str, result: dict[str, Any],
    locale: str = "pt-BR", style: str = "cinematic", num_inference_steps: int = 12,
) -> dict[str, Any]:
    root = Path(project_root).resolve()
    output_dir = Path(output_dir)
    style = style if style in _STYLE_PROMPTS else "cinematic"
    if not (result or {}).get("youtube_cover_context"):
        return {"available": False, "status": "no_context", "strategy": "synthetic_ai", "source_kind": "synthetic_ai",
                "reason": "Nenhum contexto (título/gênero/fatos observados) disponível para gerar a capa.", "candidates": []}
    subject = _prompt_subject(result, locale)

    model_value = _configured_model_path(root)
    model = Path(model_value) if model_value else None
    checkpoint_model = bool(model and model.is_file() and model.suffix.casefold() == ".safetensors")
    if model is None or (not model.is_dir() and not checkpoint_model):
        return {"available": False, "status": "model_not_configured", "strategy": "synthetic_ai", "source_kind": "synthetic_ai",
                "reason": "Nenhum modelo de imagem local configurado. Defina NOVELFINDER_COVER_IMAGE_MODEL com um "
                          "modelo diffusers já instalado (a geração local nunca baixa modelos).", "candidates": []}
    try:
        import torch
        from diffusers import AutoPipelineForText2Image
    except Exception as exc:
        return {"available": False, "status": "engine_unavailable", "strategy": "synthetic_ai", "source_kind": "synthetic_ai",
                "reason": f"diffusers/torch indisponíveis localmente: {exc}", "candidates": []}

    output_dir.mkdir(parents=True, exist_ok=True)
    prompt = f"{_STYLE_PROMPTS[style]} {subject}. {_STYLE_COMPOSITIONS[style]}" if subject else f"{_STYLE_PROMPTS[style]} {_STYLE_COMPOSITIONS[style]}"
    negative_prompt = ", ".join(
        part for part in (_NEGATIVE_PROMPTS["_default"], _NEGATIVE_PROMPTS.get(style, "")) if part
    )
    is_tiny_model = model.name.casefold() == "tiny-sd"
    requested_steps = max(4, int(num_inference_steps))
    generation_steps = min(requested_steps, 8) if is_tiny_model else max(requested_steps, 20)
    base_fingerprint = hashlib.sha256(
        json.dumps({
            "version": CREATIVE_COVER_AGENT_VERSION, "model": str(model.resolve()), "prompt": prompt,
            "negative_prompt": negative_prompt, "locale": locale, "steps": generation_steps,
            "width": _GENERATION_WIDTH, "height": _GENERATION_HEIGHT,
        }, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]

    candidates: list[dict[str, Any]] = []
    seeds = [_seed_for(subject=subject, style=style, locale=locale, offset=i) for i in range(_CANDIDATE_COUNT)]
    missing = [
        (i, seed) for i, seed in enumerate(seeds)
        if not (output_dir / f"cover_{base_fingerprint}_{seed}.png").is_file()
    ]
    cache_hit = not missing
    pipeline = None
    if missing:
        try:
            cuda = bool(torch.cuda.is_available())
            # This pinned checkpoint emits NaNs in fp16 on the supported GTX 1650.
            # Keep its inference in fp32 and offload individual layers to fit 4 GB VRAM.
            dtype = torch.float32 if is_tiny_model or checkpoint_model or not cuda else torch.float16
            if checkpoint_model:
                from diffusers import AutoencoderKL, DPMSolverMultistepScheduler, StableDiffusionPipeline

                model_config = model.parent
                vae = AutoencoderKL.from_pretrained(
                    model_config / "vae", local_files_only=True, torch_dtype=torch.float32,
                    use_safetensors=True,
                )
                pipeline = StableDiffusionPipeline.from_single_file(
                    model, config=str(model_config), local_files_only=True,
                    torch_dtype=dtype, vae=vae,
                )
                pipeline.scheduler = DPMSolverMultistepScheduler.from_config(
                    pipeline.scheduler.config,
                    algorithm_type="dpmsolver++",
                    use_karras_sigmas=True,
                )
                if dtype == torch.float16:
                    for module in pipeline.unet.modules():
                        if hasattr(module, "upcast_attention"):
                            module.upcast_attention = True
                # Keep VAE decoding in float32 to avoid fp16 overflow.
                pipeline.vae.to(dtype=torch.float32)
            else:
                pipeline = AutoPipelineForText2Image.from_pretrained(
                    model, local_files_only=True, torch_dtype=dtype,
                )
            if cuda and checkpoint_model:
                # The target desktop has a 4 GB GTX 1650; offload components to keep generation usable.
                pipeline.enable_attention_slicing("max")
                pipeline.enable_sequential_cpu_offload()
            else:
                pipeline.to("cuda" if cuda else "cpu")
                if cuda and hasattr(pipeline, "enable_attention_slicing"):
                    pipeline.enable_attention_slicing("max")
        except Exception as exc:
            return {"available": False, "status": "engine_unavailable", "strategy": "synthetic_ai", "source_kind": "synthetic_ai",
                    "reason": f"Não foi possível carregar o modelo local: {exc}", "candidates": []}
    prompt_for_generation = (
        _fit_prompt_to_tokenizer(style=style, subject=subject, tokenizer=pipeline.tokenizer)
        if pipeline is not None else prompt
    )
    negative_for_generation = (
        _fit_negative_prompt_to_tokenizer(negative_prompt, pipeline.tokenizer)
        if pipeline is not None else negative_prompt
    )

    for index, seed in enumerate(seeds):
        image_path = output_dir / f"cover_{base_fingerprint}_{seed}.png"
        if not image_path.is_file():
            device = "cuda" if (pipeline is not None and cuda) else "cpu"
            generation_diagnostics = ""
            try:
                generator = torch.Generator(device=device).manual_seed(seed)
                generation_args = {
                    "prompt": prompt_for_generation,
                    "negative_prompt": negative_for_generation,
                    "width": _GENERATION_WIDTH,
                    "height": _GENERATION_HEIGHT,
                    "num_inference_steps": generation_steps,
                    "guidance_scale": 7.0,
                    "generator": generator,
                }
                if checkpoint_model:
                    generated = pipeline(**generation_args, output_type="latent")
                    with torch.no_grad():
                        latent = generated.images.to(dtype=torch.float32)
                        scaling_factor = float(getattr(pipeline.vae.config, "scaling_factor", 0.18215))
                        decoded = pipeline.vae.decode(latent / scaling_factor, return_dict=False)[0]
                        generation_diagnostics = (
                            f"latente=[{latent.min().item():.4f},{latent.max().item():.4f}]"
                            f"/decoded=[{decoded.min().item():.4f},{decoded.max().item():.4f}]"
                        )
                        images = list(pipeline.image_processor.postprocess(
                            decoded, output_type="pil", do_denormalize=[True],
                        ) or [])
                    pipeline.maybe_free_model_hooks()
                else:
                    generated = pipeline(**generation_args)
                    images = list(getattr(generated, "images", []) or [])
                if not images:
                    raise RuntimeError("o motor local não devolveu imagem")
                image = images[0]
                if not _image_has_visible_detail(image):
                    pixel_extrema = image.convert("RGB").getextrema()
                    detail = f"; {generation_diagnostics}" if generation_diagnostics else ""
                    raise RuntimeError(
                        "o modelo devolveu uma imagem vazia ou preta; a miniatura não foi salva"
                        f" (pixels={pixel_extrema}{detail})"
                    )
                temporary = image_path.with_suffix(".partial.png")
                image.resize((_WIDTH, _HEIGHT)).save(temporary, format="PNG")
                atomic_replace_file(temporary, image_path)
            except Exception as exc:
                if not candidates:
                    return {"available": False, "status": "generation_failed", "strategy": "synthetic_ai", "source_kind": "synthetic_ai",
                            "reason": f"Geração falhou: {exc}", "error": str(exc), "candidates": []}
                break  # keep whatever candidates already generated instead of losing them to a later failure
        candidates.append({"path": str(image_path), "locale": locale, "seed": seed, "prompt_summary": subject[:200]})

    if not candidates:
        return {"available": False, "status": "generation_failed", "strategy": "synthetic_ai", "source_kind": "synthetic_ai",
                "reason": "Nenhuma capa foi gerada.", "candidates": []}

    manifest = {
        "version": CREATIVE_COVER_AGENT_VERSION, "available": True,
        "status": "cache_hit" if cache_hit else "generated", "strategy": "synthetic_ai", "source_kind": "synthetic_ai",
        "cache_hit": cache_hit, "style": style, "locale": locale, "prompt_summary": subject[:200],
        "recommended_path": candidates[0]["path"], "candidates": candidates,
    }
    atomic_write_json(output_dir / "youtube_thumbnail_candidates.json", manifest, indent=2)
    return manifest
