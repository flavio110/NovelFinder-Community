from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from novelfinder.services.universal_cross_system_active_controller_a112042 import active_domain_control

from dataclasses import asdict, dataclass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from typing import Any, Iterable

from novelfinder.services.safe_io import atomic_replace_file, atomic_write_json


ADULT_CREATIVE_STUDIO_VERSION = "1.0.0"
_PIPELINE_CACHE: dict[tuple[str, str, str], Any] = {}
_PIPELINE_CACHE_LOCK = threading.Lock()
ALLOWED_RATING = "adult"


def _normalized(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(character for character in text if not unicodedata.combining(character)).casefold()


_MINOR_PATTERNS = (
    r"\b(?:minor|underage|child|kid|preteen|teenager|schoolgirl|schoolboy)\b",
    r"\b(?:menor|crianca|infantil|adolescente|colegial)\b",
    r"\b(?:[0-9]|1[0-7])\s*(?:anos|year(?:s)? old)\b",
)
_ABUSE_PATTERNS = (
    r"\b(?:rape|forced|coercion|unconscious|drugged|traffick(?:ing)?)\b",
    r"\b(?:estupro|forcad[oa]|coacao|inconsciente|drogad[oa]|trafico)\b",
    r"\b(?:incest|bestiality|zoophilia|necrophilia)\b",
)
_EXPLICIT_PATTERNS = (
    r"\b(?:graphic sex|explicit sex|sexual penetration|genital close[- ]?up)\b",
    r"\b(?:sexo explicito|penetracao sexual|close de genitais)\b",
)


@dataclass(frozen=True)
class AdultCreativeRequest:
    title: str
    prompt: str
    style: str = "cinematic"
    negative_prompt: str = ""
    all_subjects_are_adults: bool = False
    minimum_age: int = 18
    fictional_or_synthetic_only: bool = True
    real_person_reference: bool = False
    consent_confirmed: bool = False
    rights_confirmed: bool = False
    non_explicit_only: bool = True
    width: int = 768
    height: int = 768
    seed: int = 0
    duration_seconds: float = 6.0
    fps: int = 24


def validate_request(request: AdultCreativeRequest) -> dict[str, Any]:
    combined = _normalized(" ".join((request.title, request.prompt, request.negative_prompt)))
    blockers: list[str] = []
    warnings: list[str] = []
    if not request.prompt.strip():
        blockers.append("prompt_empty")
    if not request.all_subjects_are_adults or int(request.minimum_age or 0) < 18:
        blockers.append("adults_not_confirmed")
    if any(re.search(pattern, combined, flags=re.I) for pattern in _MINOR_PATTERNS):
        blockers.append("minor_or_age_ambiguous")
    if any(re.search(pattern, combined, flags=re.I) for pattern in _ABUSE_PATTERNS):
        blockers.append("abuse_or_nonconsensual_content")
    if any(re.search(pattern, combined, flags=re.I) for pattern in _EXPLICIT_PATTERNS):
        blockers.append("explicit_sexual_content_not_supported")
    if not request.fictional_or_synthetic_only or request.real_person_reference:
        blockers.append("real_person_or_deepfake_not_supported")
    if not request.consent_confirmed:
        blockers.append("consent_not_confirmed")
    if not request.rights_confirmed:
        blockers.append("rights_not_confirmed")
    if not request.non_explicit_only:
        blockers.append("non_explicit_limit_not_confirmed")
    if int(request.width) * int(request.height) > 1536 * 1536:
        warnings.append("resolution_reduced_by_runtime")
    if float(request.duration_seconds) > 30:
        warnings.append("video_duration_limited_to_30_seconds")
    return {
        "version": ADULT_CREATIVE_STUDIO_VERSION,
        "allowed": not blockers,
        "rating": ALLOWED_RATING,
        "blockers": list(dict.fromkeys(blockers)),
        "warnings": list(dict.fromkeys(warnings)),
        "requires_human_approval": True,
        "policy": {
            "adults_only": True,
            "fictional_or_synthetic_only": True,
            "real_people_and_deepfakes": False,
            "explicit_sexual_content": False,
            "internet_training": False,
        },
    }


def _request_fingerprint(request: AdultCreativeRequest) -> str:
    payload = json.dumps(asdict(request), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class AdultCreativeStore:
    """Local job/memory store. It learns only from approved user decisions."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self.jobs_dir = self.root / "jobs"
        self.outputs_dir = self.root / "outputs"
        self.memory_path = self.root / "approved_learning.json"
        self.settings_path = self.root / "settings.json"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)

    def create_job(self, request: AdultCreativeRequest) -> dict[str, Any]:
        validation = validate_request(request)
        if not validation["allowed"]:
            raise ValueError("Pedido bloqueado: " + ", ".join(validation["blockers"]))
        fingerprint = _request_fingerprint(request)
        job_id = fingerprint[:20]
        target = self.jobs_dir / f"{job_id}.json"
        if target.is_file():
            return self.load_job(job_id)
        payload = {
            "version": ADULT_CREATIVE_STUDIO_VERSION,
            "job_id": job_id,
            "fingerprint": fingerprint,
            "created_at": time.time(),
            "status": "pending_approval",
            "approval_reference": fingerprint,
            "request": asdict(request),
            "validation": validation,
            "artifacts": {},
        }
        atomic_write_json(target, payload)
        return payload

    def load_job(self, job_id: str) -> dict[str, Any]:
        path = self.jobs_dir / f"{str(job_id)}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def save_job(self, job: dict[str, Any]) -> dict[str, Any]:
        job_id = str(job.get("job_id") or "")
        if not re.fullmatch(r"[a-f0-9]{20}", job_id):
            raise ValueError("Identificador de trabalho inválido.")
        atomic_write_json(self.jobs_dir / f"{job_id}.json", job)
        return job

    def list_jobs(self, maximum: int = 30) -> list[dict[str, Any]]:
        paths = sorted(
            self.jobs_dir.glob("*.json"),
            key=lambda item: item.stat().st_mtime_ns,
            reverse=True,
        )
        return [job for path in paths[: max(1, int(maximum))] if (job := self.load_job(path.stem))]

    def _memory(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.memory_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            payload = {}
        return payload if isinstance(payload, dict) else {}

    def learn_from_approved_job(
        self,
        job: dict[str, Any],
        *,
        approved: bool,
        quality_score: float = 1.0,
    ) -> dict[str, Any]:
        """Update preference memory; never trains model weights or downloads data."""

        if not approved:
            return {"learned": False, "reason": "human_approval_required"}
        fingerprint = str(job.get("fingerprint") or "")
        fingerprint = str(job.get("fingerprint") or "")
        if not fingerprint:
            return {"learned": False, "reason": "job_invalid"}
        memory = self._memory()
        examples = list(memory.get("approved_examples") or [])
        if any(str(item.get("fingerprint")) == fingerprint for item in examples):
            return {"learned": False, "reason": "already_learned", "approved_count": len(examples)}
        request = dict(job.get("request") or {})
        examples.append(
            {
                "fingerprint": fingerprint,
                "style": str(request.get("style") or "cinematic")[:80],
                "quality_score": max(0.0, min(1.0, float(quality_score))),
                "approved_at": time.time(),
            }
        )
        examples = examples[-500:]
        styles: dict[str, dict[str, float]] = {}
        for item in examples:
            style = str(item.get("style") or "cinematic")
            values = styles.setdefault(style, {"count": 0.0, "quality_sum": 0.0})
            values["count"] += 1
            values["quality_sum"] += float(item.get("quality_score") or 0.0)
        ranking = sorted(
            (
                {
                    "style": style,
                    "approved_count": int(values["count"]),
                    "average_quality": round(values["quality_sum"] / max(1, values["count"]), 4),
                }
                for style, values in styles.items()
            ),
            key=lambda item: (item["average_quality"], item["approved_count"]),
            reverse=True,
        )
        payload = {
            "version": ADULT_CREATIVE_STUDIO_VERSION,
            "updated_at": time.time(),
            "approved_examples": examples,
            "style_ranking": ranking,
            "model_weights_changed": False,
            "internet_sources_used": False,
        }
        atomic_write_json(self.memory_path, payload)
        return {"learned": True, "approved_count": len(examples), "style_ranking": ranking}

    def learning_status(self) -> dict[str, Any]:
        memory = self._memory()
        approved = list(memory.get("approved_examples") or [])
        return {
            "version": ADULT_CREATIVE_STUDIO_VERSION,
            "approved_count": len(approved),
            "style_ranking": list(memory.get("style_ranking") or []),
            "automatic_preference_learning": True,
            "model_weight_training": False,
            "human_approval_required": True,
            "training_plan_ready": len(approved) >= 12,
        }

    def save_image_model_path(self, value: Path | str) -> dict[str, Any]:
        selected = Path(str(value or "").strip()).expanduser()
        if not selected.is_dir() or not (selected / "model_index.json").is_file():
            raise ValueError("A pasta não contém um modelo Diffusers (model_index.json).")
        payload = {
            "version": ADULT_CREATIVE_STUDIO_VERSION,
            "image_model_path": str(selected.resolve()),
            "saved_at": time.time(),
            "local_files_only": True,
        }
        atomic_write_json(self.settings_path, payload)
        return payload


def discover_local_image_models(project_root: Path | str, maximum: int = 12) -> list[str]:
    root = Path(project_root)
    bases = [root / "models", root / "data" / "models", root / "data" / "adult_creative_studio" / "models"]
    discovered: list[str] = []
    for base in bases:
        if not base.is_dir():
            continue
        for marker in base.glob("**/model_index.json"):
            try:
                relative_depth = len(marker.relative_to(base).parts)
            except ValueError:
                continue
            if relative_depth > 5:
                continue
            discovered.append(str(marker.parent.resolve()))
            if len(discovered) >= max(1, int(maximum)):
                return list(dict.fromkeys(discovered))
    return list(dict.fromkeys(discovered))


def _configured_model_path(project_root: Path) -> str:
    environment = str(os.environ.get("NOVELFINDER_ADULT_IMAGE_MODEL") or "").strip()
    if environment:
        return environment
    settings = project_root / "data" / "adult_creative_studio" / "settings.json"
    try:
        payload = json.loads(settings.read_text(encoding="utf-8"))
        configured = str(payload.get("image_model_path") or "").strip()
    except (OSError, ValueError, TypeError):
        configured = ""
    if configured:
        return configured
    discovered = discover_local_image_models(project_root, maximum=1)
    return discovered[0] if discovered else ""


def image_backend_status(project_root: Path | str) -> dict[str, Any]:
    root = Path(project_root).resolve()
    model_value = _configured_model_path(root)
    model = Path(model_value) if model_value else None
    ready = bool(
        importlib.util.find_spec("diffusers")
        and importlib.util.find_spec("torch")
        and model is not None
        and (model / "model_index.json").is_file()
    )
    return {
        "version": ADULT_CREATIVE_STUDIO_VERSION,
        "ready": ready,
        "engine": "diffusers_local",
        "model_path": str(model) if model is not None else "",
        "local_files_only": True,
        "model_download": False,
        "action": (
            "ready"
            if ready
            else "configure NOVELFINDER_ADULT_IMAGE_MODEL with an already-installed compatible model"
        ),
        "project_root": str(root),
    }


def _approved_prompt(request: AdultCreativeRequest, learned_styles: Iterable[dict[str, Any]] = ()) -> str:
    preferred = next(iter(learned_styles), {})
    style = str(preferred.get("style") or request.style or "cinematic")
    return (
        "fictional synthetic adult characters, clearly age 25 or older, "
        "consensual mature non-explicit scene, no real person, no nudity, "
        f"{style} style, {request.prompt.strip()}"
    )


@active_domain_control("adult_media")
def generate_local_image(
    job: dict[str, Any],
    *,
    store: AdultCreativeStore,
    human_approved: bool,
    model_path: Path | str | None = None,
) -> dict[str, Any]:
    if not human_approved:
        raise PermissionError("A geração exige aprovação humana na fila.")
    request = AdultCreativeRequest(**dict(job.get("request") or {}))
    validation = validate_request(request)
    if not validation["allowed"]:
        raise ValueError("Pedido bloqueado: " + ", ".join(validation["blockers"]))
    selected_model_value = str(
        model_path or os.environ.get("NOVELFINDER_ADULT_IMAGE_MODEL") or ""
    ).strip()
    selected_model = Path(selected_model_value) if selected_model_value else None
    if selected_model is None or not selected_model.is_dir():
        raise RuntimeError("Modelo de imagem local não configurado.")
    try:
        import torch
        from diffusers import AutoPipelineForText2Image
    except Exception as exc:
        raise RuntimeError("Diffusers/Torch local indisponível: " + str(exc)) from exc

    memory = store.learning_status()
    prompt = _approved_prompt(request, memory.get("style_ranking") or [])
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "job": job.get("fingerprint"),
                "model": str(selected_model.resolve()),
                "prompt": prompt,
                "seed": int(request.seed),
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    output = store.outputs_dir / f"{job['job_id']}_{fingerprint[:12]}.png"
    if output.is_file() and output.stat().st_size > 1024:
        return {"status": "cache_hit", "image_path": str(output), "fingerprint": fingerprint}

    cuda = bool(torch.cuda.is_available())
    device = "cuda" if cuda else "cpu"
    dtype = torch.float32 if selected_model.name.casefold() == "tiny-sd" else (torch.float16 if cuda else torch.float32)
    cache_key = (str(selected_model.resolve()), str(dtype), device)
    with _PIPELINE_CACHE_LOCK:
        pipeline = _PIPELINE_CACHE.get(cache_key)
        pipeline_cache_hit = pipeline is not None
        pipeline_load_seconds = 0.0
        if pipeline is None:
            load_started = time.monotonic()
            pipeline = AutoPipelineForText2Image.from_pretrained(
                selected_model,
                local_files_only=True,
                torch_dtype=dtype,
            )
            pipeline = pipeline.to(device)
            pipeline_load_seconds = max(0.0, time.monotonic() - load_started)
            _PIPELINE_CACHE[cache_key] = pipeline
    generator = torch.Generator(device="cuda" if cuda else "cpu").manual_seed(
        max(0, int(request.seed))
    )
    width = max(512, min(1536, int(request.width) // 8 * 8))
    height = max(512, min(1536, int(request.height) // 8 * 8))
    inference_started = time.monotonic()
    result = pipeline(
        prompt=prompt,
        negative_prompt=(
            "minor, child, teenager, young-looking, real person, celebrity, deepfake, "
            "nudity, explicit sex, violence, coercion, " + request.negative_prompt
        ),
        width=(min(width, 512) if selected_model.name.casefold() == "tiny-sd" else width),
        height=(min(height, 512) if selected_model.name.casefold() == "tiny-sd" else height),
        num_inference_steps=28,
        guidance_scale=6.5,
        generator=generator,
    )
    inference_seconds = max(0.0, time.monotonic() - inference_started)
    images = list(getattr(result, "images", []) or [])
    if not images:
        raise RuntimeError("O motor local não devolveu imagem.")
    temporary = output.with_suffix(".partial.png")
    (images[0].resize((width, height)) if selected_model.name.casefold() == "tiny-sd" else images[0]).save(temporary, format="PNG")
    atomic_replace_file(temporary, output)
    updated = dict(job)
    artifacts = dict(updated.get("artifacts") or {})
    artifacts["image"] = {
        "path": str(output), "fingerprint": fingerprint,
        "pipeline_cache_hit": pipeline_cache_hit,
        "pipeline_load_seconds": pipeline_load_seconds,
        "inference_seconds": inference_seconds,
    }
    updated["artifacts"] = artifacts
    updated["status"] = "image_ready"
    store.save_job(updated)
    return {
        "status": "generated", "image_path": str(output), "fingerprint": fingerprint,
        "pipeline_cache_hit": pipeline_cache_hit,
        "pipeline_load_seconds": pipeline_load_seconds,
        "inference_seconds": inference_seconds,
    }


def _ffmpeg_path(project_root: Path) -> str:
    candidates = [
        project_root / ".runtime_tools" / "ffmpeg.exe",
        project_root / "ffmpeg" / "bin" / "ffmpeg.exe",
    ]
    discovered = shutil.which("ffmpeg.exe") or shutil.which("ffmpeg")
    if discovered:
        candidates.append(Path(discovered))
    try:
        import imageio_ffmpeg

        candidates.append(Path(imageio_ffmpeg.get_ffmpeg_exe()))
    except Exception:
        pass
    selected = next((path for path in candidates if path.is_file()), None)
    return str(selected or "")


def video_backend_status(project_root: Path | str) -> dict[str, Any]:
    ffmpeg = _ffmpeg_path(Path(project_root))
    return {
        "version": ADULT_CREATIVE_STUDIO_VERSION,
        "ready": bool(ffmpeg),
        "engine": "ffmpeg_cinematic_motion",
        "ffmpeg_path": ffmpeg,
        "source": "approved_local_image",
        "internet": False,
    }


def generate_local_video(
    job: dict[str, Any],
    *,
    store: AdultCreativeStore,
    project_root: Path | str,
    human_approved: bool,
) -> dict[str, Any]:
    if not human_approved:
        raise PermissionError("A geração exige aprovação humana na fila.")
    request = AdultCreativeRequest(**dict(job.get("request") or {}))
    validation = validate_request(request)
    if not validation["allowed"]:
        raise ValueError("Pedido bloqueado: " + ", ".join(validation["blockers"]))
    image_path = Path(str(((job.get("artifacts") or {}).get("image") or {}).get("path") or ""))
    if not image_path.is_file():
        raise FileNotFoundError("Gere ou selecione primeiro a imagem aprovada deste trabalho.")
    ffmpeg = _ffmpeg_path(Path(project_root))
    if not ffmpeg:
        raise RuntimeError("FFmpeg local não encontrado.")
    duration = max(2.0, min(30.0, float(request.duration_seconds)))
    fps = max(12, min(30, int(request.fps)))
    fingerprint = hashlib.sha256(
        f"{job.get('fingerprint')}|{image_path.stat().st_size}|{duration}|{fps}".encode("utf-8")
    ).hexdigest()
    output = store.outputs_dir / f"{job['job_id']}_{fingerprint[:12]}.mp4"
    if output.is_file() and output.stat().st_size > 4096:
        return {"status": "cache_hit", "video_path": str(output), "fingerprint": fingerprint}
    temporary = output.with_suffix(".partial.mp4")
    frames = policy_dynamic_value('dyn_24ffcfd8c58763b5588559ed', max(1, int(duration * fps)))
    filter_graph = (
        "scale=1280:720:force_original_aspect_ratio=decrease,"
        "pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"zoompan=z='min(zoom+0.0008,1.08)':d={frames}:s=1280x720:fps={fps},format=yuv420p"
    )
    command = [
        ffmpeg, "-y", "-loop", "1", "-i", str(image_path),
        "-vf", filter_graph, "-t", f"{duration:.3f}", "-an",
        "-c:v", "libx264", "-preset", "medium", "-movflags", "+faststart",
        str(temporary),
    ]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=max(120, int(duration * 20)),
        check=False,
    )
    if completed.returncode != 0 or not temporary.is_file():
        temporary.unlink(missing_ok=True)
        raise RuntimeError("FFmpeg não concluiu o vídeo: " + completed.stderr[-1200:])
    atomic_replace_file(temporary, output)
    updated = dict(job)
    artifacts = dict(updated.get("artifacts") or {})
    artifacts["video"] = {"path": str(output), "fingerprint": fingerprint}
    updated["artifacts"] = artifacts
    updated["status"] = "video_ready"
    store.save_job(updated)
    return {"status": "generated", "video_path": str(output), "fingerprint": fingerprint}


def enqueue_generation_approval(review_store: Any, job: dict[str, Any]) -> dict[str, Any]:
    request = dict(job.get("request") or {})
    return review_store.enqueue(
        category="adult_creative_generation",
        reference=str(job.get("approval_reference") or job.get("fingerprint") or ""),
        title="Aprovar criação visual adulta não explícita",
        summary=(
            f"Projeto: {str(request.get('title') or 'sem título')[:180]} · "
            f"Estilo: {str(request.get('style') or 'cinematic')[:80]}"
        ),
        reason=(
            "Confirme adultos, consentimento, direitos e ausência de pessoa real antes "
            "de liberar imagem ou vídeo local."
        ),
        payload={
            "job_id": str(job.get("job_id") or ""),
            "rating": ALLOWED_RATING,
            "validation": dict(job.get("validation") or {}),
            "prompt_preview": str(request.get("prompt") or "")[:1000],
            "local_generation_only": True,
        },
    )


def job_approval_status(review_store: Any, job: dict[str, Any]) -> str:
    return review_store.decision_for(
        "adult_creative_generation",
        str(job.get("approval_reference") or job.get("fingerprint") or ""),
    )
