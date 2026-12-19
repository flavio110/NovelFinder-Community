"""One status and invocation surface for NovelFinder's existing local media engines."""
from __future__ import annotations

import json
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
VERSION = "1.0"


def registry_status() -> dict[str, Any]:
    media_canary_path = ROOT / "data" / "diagnostics" / "media_generation_canaries.json"
    try:
        media_canaries = json.loads(media_canary_path.read_text(encoding="utf-8-sig"))
        if not isinstance(media_canaries, dict):
            media_canaries = {}
    except (OSError, ValueError, TypeError):
        media_canaries = {}
    runtime_canary_path = ROOT / "data" / "diagnostics" / "runtime_capability_canaries.json"
    try:
        runtime_canaries = json.loads(runtime_canary_path.read_text(encoding="utf-8-sig"))
        if not isinstance(runtime_canaries, dict):
            runtime_canaries = {}
    except (OSError, ValueError, TypeError):
        runtime_canaries = {}
    from novelfinder.services.adult_creative_studio import image_backend_status as adult_image
    from novelfinder.services.creative_cover_agent import image_backend_status as cover_image
    from novelfinder.services.hermes_local_sidecar_r453 import hermes_executable, load_policy as load_hermes_policy
    from novelfinder.services.video_engine_v2 import ffmpeg_path
    from novelfinder.services.xtts_voice import xtts_status

    image = cover_image(ROOT)
    adult = adult_image(ROOT)
    voice = xtts_status(ROOT)
    try:
        from novelfinder.services.tts_transport_controller import tts_transport_status
        voice_transport = tts_transport_status()
    except Exception:
        voice_transport = {"ok": False, "preferred_backend": "", "usable_backends": [], "fallback_order": [], "backends": []}
    from novelfinder.services.dubbing import multimedia_status
    multimedia = multimedia_status()
    edge_ready = bool(multimedia.get("edge_tts_ready"))
    hermes_policy = load_hermes_policy(ROOT)
    hermes = {"api_ready": bool(hermes_executable(ROOT).is_file() and hermes_policy.enabled), "native_base_url": "http://127.0.0.1:8642", "health_on_demand": True}
    bank = ROOT / "data" / "voice_bank" / "authorized"
    voices = len(list(bank.glob("*.wav"))) if bank.is_dir() else 0
    ffmpeg = ffmpeg_path()
    try:
        from novelfinder.services.live_speech_frontend import optional_backend_probe
        asr_status = optional_backend_probe()
    except Exception:
        asr_status = {}
    try:
        from novelfinder.services.neural_audio_bridge import neural_cast_engine_status
        diarization_status = neural_cast_engine_status(ROOT)
    except Exception:
        diarization_status = {"fallback_ready": False}
    try:
        from novelfinder.services.resource_compute_broker import ResourceComputeBroker
        broker = ResourceComputeBroker(ROOT)
        search = broker.search_status()
    except Exception:
        search = {}
    # Keep SMB reads out of the UI thread. Only a completed passive observation
    # can indicate readiness. Reuse the bounded probe across rapid rerenders.
    try:
        from novelfinder.services.worker_health_process import isolated_worker_status
        worker = isolated_worker_status(ROOT, passive=True, wait_timeout=0.05, result_ttl=10.0)
    except Exception:
        worker = {"eligible": False, "checked": False, "passive": True}
    try:
        from novelfinder.services.local_codex_bridge import local_codex_status
        codex_local = local_codex_status()
    except Exception:
        codex_local = {"ready": False, "provider": "ollama", "sandbox": "read-only"}
    try:
        from novelfinder.services.omniroute_bridge import omniroute_status
        omniroute = dict(omniroute_status() or {})
    except Exception as exc:
        omniroute = {"ready": False, "service_running": False, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "version": VERSION,
        "capabilities": {
            "music": {
                "ready": True,
                "verified_ready": bool((media_canaries.get("music") or {}).get("passed")),
                "canary_passed": bool((media_canaries.get("music") or {}).get("passed")),
                "canary_path": str((media_canaries.get("music") or {}).get("path") or ""),
                "engine": "original_music_synth",
                "mode": "local_procedural",
            },
            "image": {
                "ready": bool(image["ready"]),
                "verified_ready": bool(image["ready"] and (media_canaries.get("image") or {}).get("passed")),
                "canary_passed": bool((media_canaries.get("image") or {}).get("passed")),
                "canary_candidate_count": int((media_canaries.get("image") or {}).get("candidate_count") or 0),
                "engine": "diffusers",
                "model_path": image["model_path"],
                "adult_ready": bool(adult["ready"]),
            },
            "voice": {
                "ready": bool(voice_transport.get("ok")),
                "engine": (
                    "edge_tts" if voice_transport.get("preferred_backend") == "edge"
                    else str(voice_transport.get("preferred_backend") or "")
                ),
                "preferred_backend": str(voice_transport.get("preferred_backend") or ""),
                "fallback_order": list(voice_transport.get("fallback_order") or []),
                "available_backends": list(voice_transport.get("available_backends") or []),
                "usable_backends": list(voice_transport.get("usable_backends") or []),
                "authorized_voices": voices,
                "xtts_installed_ready": bool(voice.get("available")),
                "xtts_usable": bool("xtts_v2" in (voice_transport.get("usable_backends") or [])),
                "xtts_authorization_pending": bool(voice.get("available") and not voices),
                "xtts_license": str(voice.get("license") or ""),
                "xtts_license_scope": "non_commercial" if "non-commercial" in str(voice.get("license") or "").casefold() else "unknown",
                "edge_ready": bool("edge" in (voice_transport.get("usable_backends") or [])),
                "sapi_ready": bool("sapi" in (voice_transport.get("usable_backends") or [])),
                "usable": bool(voice_transport.get("ok")),
                "canary_passed": bool((runtime_canaries.get("voice") or {}).get("passed") or voice.get("canary_passed")),
                "verified_ready": bool(voice_transport.get("ok") and (runtime_canaries.get("voice") or {}).get("passed")),
                "status": voice_transport,
            },
            "video": {
                "ready": bool(ffmpeg),
                "verified_ready": bool(ffmpeg and (runtime_canaries.get("video") or {}).get("passed")),
                "canary_passed": bool((runtime_canaries.get("video") or {}).get("passed")),
                "canary_path": str((runtime_canaries.get("video") or {}).get("path") or ""),
                "engine": "ffmpeg",
                "executable": ffmpeg or "",
            },
            "hermes": {
                "ready": bool(hermes["api_ready"]),
                "verified_ready": bool((runtime_canaries.get("hermes") or {}).get("passed")),
                "canary_passed": bool((runtime_canaries.get("hermes") or {}).get("passed")),
                "canary_model": str((runtime_canaries.get("hermes") or {}).get("model") or ""),
                "engine": "hermes_native",
                "endpoint": hermes.get("native_base_url", "http://127.0.0.1:8642"),
            },
            "omniroute": {
                "ready": bool(omniroute.get("ready")),
                "verified_ready": bool(omniroute.get("inference_ready")),
                "canary_passed": bool(omniroute.get("inference_ready")),
                "service_running": bool(omniroute.get("service_running") or omniroute.get("ready")),
                "auth_pending": str(omniroute.get("reason") or "") == "auth_required_no_valid_key",
                "engine": "omniroute",
                "endpoint": str(omniroute.get("endpoint") or "http://127.0.0.1:20128/v1"),
                "model": str(omniroute.get("default_model") or "auto/best-free"),
                "status": omniroute,
            },
            "internet": {
                "ready": bool(search.get("searxng") or search.get("ddgs")),
                "verified_ready": bool((runtime_canaries.get("internet") or {}).get("passed")),
                "canary_passed": bool((runtime_canaries.get("internet") or {}).get("passed")),
                "canary_provider": str((runtime_canaries.get("internet") or {}).get("provider") or ""),
                "engine": "+".join(name for name in ("searxng", "ddgs") if search.get(name)) or "none",
                "status": search,
            },
            "worker": {
                "ready": bool(worker.get("eligible")),
                "verified_ready": bool(
                    worker.get("eligible")
                    and worker.get("heartbeat_online")
                    and (worker.get("executor_package") or {}).get("installed_matches_package")
                ),
                "canary_passed": bool(
                    worker.get("eligible")
                    and worker.get("heartbeat_online")
                    and (worker.get("executor_package") or {}).get("installed_matches_package")
                ),
                "engine": "nf-worker01",
                "status": worker,
            },
            "codex_local": {
                "ready": bool(codex_local.get("ready")),
                "engine": "codex+ollama",
                "model": codex_local.get("model"),
                "sandbox": str(codex_local.get("sandbox") or "read-only"),
                "workspace_write_ready": bool(codex_local.get("workspace_write_enabled")),
                "workspace_write_mode": "structured" if codex_local.get("workspace_write_enabled") else "disabled",
                "internet_context_ready": bool(codex_local.get("internet_context_enabled")),
                "worker_context_ready": bool(codex_local.get("worker_context_enabled")),
                "danger_full_access": False,
                "verified_ready": bool((runtime_canaries.get("codex_local") or {}).get("passed")),
                "canary_passed": bool((runtime_canaries.get("codex_local") or {}).get("passed")),
                "canary_profile": str((runtime_canaries.get("codex_local") or {}).get("profile") or ""),
                "status": codex_local,
            },
            "asr": {
                "ready": bool((asr_status.get("faster_whisper") or {}).get("model_path_exists")),
                "verified_ready": bool((runtime_canaries.get("asr") or {}).get("passed")),
                "canary_passed": bool((runtime_canaries.get("asr") or {}).get("passed")),
                "canary_path": str((runtime_canaries.get("asr") or {}).get("path") or ""),
                "engine": "faster_whisper",
                "status": asr_status,
            },
            "diarization": {
                "ready": bool(
                    (diarization_status.get("sortformer") or {}).get("functional")
                    or (diarization_status.get("pyannote") or {}).get("functional")
                ),
                "engine": (
                    "sortformer_cpp" if (diarization_status.get("sortformer") or {}).get("canary_passed")
                    else "pyannote" if (diarization_status.get("pyannote") or {}).get("functional")
                    else "acoustic_local"
                ),
                "verified_ready": bool(
                    (diarization_status.get("sortformer") or {}).get("canary_passed")
                    or (diarization_status.get("speechbrain_ecapa") or {}).get("canary_passed")
                ),
                "canary_passed": bool(
                    (diarization_status.get("sortformer") or {}).get("canary_passed")
                    or (diarization_status.get("speechbrain_ecapa") or {}).get("canary_passed")
                ),
                "fallback_ready": bool(diarization_status.get("fallback_ready")),
                "status": diarization_status,
            },
        },
    }


def _output(suffix: str) -> Path:
    folder = ROOT / "data" / "chat_media"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (uuid.uuid4().hex + suffix)


def _safe_media_input(value: str, suffixes: set[str]) -> Path:
    candidate = Path(value).resolve()
    if not candidate.is_file() or candidate.suffix.casefold() not in suffixes:
        raise ValueError("media_input_invalid")
    try:
        candidate.relative_to((ROOT / "data").resolve())
    except ValueError as exc:
        raise ValueError("media_input_outside_project_data") from exc
    return candidate


def invoke_local_capability(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    name = str(name).casefold().strip()
    payload = dict(payload or {})
    if name == "music":
        from novelfinder.services.original_music_synth import OriginalMusicRequest, synthesize_original_music
        request = OriginalMusicRequest(
            duration_seconds=float(payload.get("duration_seconds", 10)),
            mood=str(payload.get("mood") or "neutral"),
            intensity=float(payload.get("intensity", 0.25)),
        )
        return {"ok": True, **synthesize_original_music(output_path=_output(".wav"), request=request)}
    if name == "image":
        from novelfinder.services.chat_router import _tool_generate_image
        return _tool_generate_image(str(payload.get("prompt") or ""), adult=bool(payload.get("adult", False)))
    if name == "voice":
        text_value = str(payload.get("text") or "").strip()
        language = str(payload.get("language") or "pt-BR")
        reference = str(payload.get("reference") or "").strip()
        if reference:
            from novelfinder.services.authorized_voice_bank import bank_snapshot
            from novelfinder.services.voice_backend_policy import production_backend_allowed
            from novelfinder.services.xtts_voice import synthesize_xtts_batch, xtts_status

            try:
                reference_path = _safe_media_input(reference, {".wav"})
            except ValueError as exc:
                return {
                    "ok": False,
                    "reason": str(exc),
                    "engine": "xtts_v2",
                    "fallback_available": "edge_tts",
                }
            bank = bank_snapshot(ROOT)
            authorized_paths = {
                str(Path(str(item.get("path") or "")).resolve())
                for item in (bank.get("entries") or [])
                if str(item.get("path") or "")
            }
            if str(reference_path.resolve()) not in authorized_paths:
                return {
                    "ok": False,
                    "reason": "xtts_reference_not_authorized",
                    "engine": "xtts_v2",
                    "fallback_available": "edge_tts",
                }
            if not production_backend_allowed("xtts"):
                return {
                    "ok": False,
                    "reason": "xtts_policy_disabled",
                    "engine": "xtts_v2",
                    "requires_policy_enable": True,
                    "fallback_available": "edge_tts",
                }
            if not bool(xtts_status(ROOT).get("available")):
                return {
                    "ok": False,
                    "reason": "xtts_backend_not_ready",
                    "engine": "xtts_v2",
                    "fallback_available": "edge_tts",
                }
            output = _output(".wav")
            rows = synthesize_xtts_batch([{
                "text": text_value or "Teste de voz do NovelFinder.",
                "reference": str(reference_path),
                "language": language,
                "output": str(output),
            }])
            return {
                "ok": output.is_file() and output.stat().st_size > 44,
                "audio_path": str(output),
                "engine": "xtts_v2",
                "results": rows,
                "authorized_reference": True,
            }
        from novelfinder.services.dubbing import create_voice_sample
        profile = {"backend": "edge", "voice": str(payload.get("voice") or "pt-BR-FranciscaNeural"), "label": "Edge"}
        output = create_voice_sample(profile=profile, output_dir=ROOT / "data" / "chat_media",
                                     language=language, text=text_value or "Teste de voz do NovelFinder.")
        return {"ok": output.is_file(), "audio_path": str(output), "engine": "edge_tts", "results": []}
    if name == "video":
        from novelfinder.services.video_engine_v2 import ffmpeg_path
        image = _safe_media_input(str(payload.get("image_path") or ""), {".png", ".jpg", ".jpeg"})
        audio = _safe_media_input(str(payload.get("audio_path") or ""), {".wav", ".mp3", ".m4a"})
        ffmpeg = ffmpeg_path()
        if not ffmpeg:
            return {"ok": False, "reason": "ffmpeg_unavailable"}
        output = _output(".mp4")
        command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                   "-loop", "1", "-framerate", "1", "-i", str(image), "-i", str(audio),
                   "-vf", "scale=640:640,format=yuv420p", "-c:v", "libx264", "-c:a", "aac",
                   "-shortest", "-t", "120", str(output)]
        subprocess.run(command, check=True, timeout=180)
        return {"ok": output.is_file() and output.stat().st_size > 1000, "video_path": str(output)}
    raise KeyError(name)


def _bounded_git(*args: str, timeout: int = 15) -> dict[str, Any]:
    command = ["git", *args]
    try:
        proc = subprocess.run(
            command, cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, shell=False,
        )
    except Exception as exc:
        return {"ok": False, "returncode": -1, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": (proc.stdout or "")[-12000:],
        "stderr": (proc.stderr or "")[-4000:],
        "command": command,
    }


def _safe_test_target(prompt: str) -> str | None:
    match = re.search(r"(?i)\b(tests[/\\][A-Za-z0-9_./\\-]+\.py)\b", str(prompt or ""))
    if not match:
        return None
    raw = match.group(1).replace("\\", "/")
    candidate = (ROOT / raw).resolve()
    tests_root = (ROOT / "tests").resolve()
    try:
        candidate.relative_to(tests_root)
    except ValueError:
        return None
    if not candidate.is_file() or candidate.suffix.casefold() != ".py":
        return None
    return str(candidate.relative_to(ROOT))


def _run_pytest_bounded(target: str | None = None, timeout: int = 180) -> dict[str, Any]:
    python = ROOT / "venv" / "Scripts" / "python.exe"
    if not python.is_file():
        return {"ok": False, "reason": "project_python_missing"}
    command = [str(python), "-m", "pytest", "-q"]
    if target:
        command.append(str(target))
    try:
        proc = subprocess.run(
            command, cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, shell=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "pytest_timeout", "command": command}
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}", "command": command}
    combined = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else ""))[-16000:]
    return {"ok": proc.returncode == 0, "returncode": proc.returncode, "output": combined, "command": command}


def _compile_safe_project_file(prompt: str) -> dict[str, Any]:
    from novelfinder.services.chat_router import _extract_file_path, _safe_code_path
    raw = _extract_file_path(prompt)
    path = _safe_code_path(raw or "") if raw else None
    if path is None or path.suffix.casefold() != ".py":
        return {"ok": False, "reason": "python_file_not_found_or_not_authorized"}
    try:
        import py_compile
        py_compile.compile(str(path), doraise=True)
    except Exception as exc:
        return {"ok": False, "reason": "compile_failed", "error": f"{type(exc).__name__}: {exc}", "file": str(path)}
    return {"ok": True, "file": str(path.relative_to(ROOT))}


def chat_action(prompt: str, last_media: dict[str, str] | None = None) -> dict[str, Any] | None:
    text = str(prompt or "").strip()
    lower = text.casefold()
    media = dict(last_media or {})

    # Match the explicit structured command before generic worker/status/Codex
    # keyword routes, including keywords inside JSON string values.
    prefix = re.match(r"^worker\s+tarefa\s*:", text, flags=re.IGNORECASE)
    if prefix:
        raw = text[prefix.end():].strip()
        def unique_pairs(items):
            result = {}
            for key, value in items:
                if key in result:
                    raise ValueError("DUPLICATE_JSON_KEY")
                result[key] = value
            return result
        def reject_constant(value):
            raise ValueError("NONFINITE_JSON")
        try:
            if len(raw.encode("utf-8")) > 128 * 1024:
                raise ValueError("TYPED_TASK_JSON_LIMIT")
            task = json.loads(raw, object_pairs_hook=unique_pairs, parse_constant=reject_constant)
            if not isinstance(task, dict):
                raise ValueError("TYPED_TASK_JSON_OBJECT_REQUIRED")
        except (ValueError, UnicodeError, RecursionError):
            return {"text": "Tarefa worker invalida.", "result": {"ok": False, "reason": "TYPED_TASK_JSON_INVALID"}}
        from novelfinder.services.local_codex_bridge import ask_local_codex
        result = ask_local_codex("", light_task=task, allow_write=False, use_web=False, use_worker=True)
        return {"text": str(result.get("text") or result.get("reason") or "Tarefa worker sem resultado."),
                "result": result}

    if re.search(r"\b(capacidades|capabilities|ferramentas locais|local tools)\b", lower):
        caps = registry_status()["capabilities"]
        labels = []
        for key, value in caps.items():
            if key == "omniroute" and value.get("service_running") and value.get("auth_pending"):
                state = "online; API aguarda chave registrada"
            else:
                state = "pronto" if value["ready"] else "indisponível"
            labels.append(f"{key}: {state}")
        return {"text": "; ".join(labels), "status": caps}

    if re.search(r"\b(status|estado|teste|testar|test)\b", lower) and re.search(r"\bomniroute\b", lower):
        from novelfinder.services.omniroute_bridge import omniroute_status, chat_text as omniroute_chat
        status = omniroute_status()
        if re.search(r"\b(teste|testar|test)\b", lower) and status.get("ready"):
            text_out, meta = omniroute_chat(system="Responda de forma curta.", user="Responda apenas: OMNIROUTE OK", model="auto", max_tokens=16, timeout=20)
            if text_out:
                return {"text": "OmniRoute respondeu com sucesso: " + text_out, "status": status, "result": meta}
            return {"text": "OmniRoute está ativo, mas a rota automática falhou no provedor selecionado: " + str(meta.get("error") or "falha desconhecida"), "status": status, "result": meta}
        if status.get("ready"):
            return {"text": f"OmniRoute est? pronto em {status.get('endpoint')} (model={status.get('default_model') or 'auto/best-free'}).", "status": status}
        if status.get("service_running") and status.get("reason") == "auth_required_no_valid_key":
            return {"text": "OmniRoute está online, mas a API /v1 aguarda uma chave registrada válida. Ollama continua ativo e é usado primeiro.", "status": status}
        return {"text": "OmniRoute não está pronto.", "status": status}

    if re.search(r"\b(status|estado|verificar|verifique|check)\b", lower) and re.search(
        r"\b(clis?|ias?|ai|claude|gemini|codex cloud)\b", lower
    ):
        from novelfinder.services.ai_cli_status import probe_cli_status
        status = probe_cli_status()
        lines = []
        for name in ("claude", "codex", "gemini"):
            item = status[name]
            installed = "instalado" if item.get("installed") else "ausente"
            cloud = "login cloud ativo" if item.get("cloud_authenticated") else "login cloud pendente"
            extra = " / perfil local pronto" if name == "codex" and item.get("local_profile_ready") else ""
            lines.append(f"{name.title()}: {installed}, {cloud}{extra}")
        return {"text": "Status das CLIs de IA:\n- " + "\n- ".join(lines), "status": status}

    if re.search(r"\b(codex(?:-nf)?|codex local)\b", lower):
        from novelfinder.services.local_codex_bridge import (
            ask_local_codex, local_codex_request_options, local_codex_status,
        )
        status = local_codex_status()
        if re.search(r"\b(status|estado)\b", lower):
            if status.get("ready"):
                workspace = "workspace-write pronto" if status.get("workspace_write_enabled") else "workspace-write desativado"
                return {
                    "text": f"Codex local está pronto em Ollama; read-only padrão e {workspace}.",
                    "status": status,
                }
            return {"text": "Codex local não está pronto.", "status": status}
        if re.search(r"\b(teste|testar|test)\b", lower):
            result = ask_local_codex("Responda apenas: LOCAL CODEX OK", timeout=120, allow_write=False, use_web=False, use_worker=False)
        else:
            query = re.sub(r"(?i)\b(use|usar|use o|usa o|pergunte ao|pergunta ao|com|codex(?:-nf)?|local)\b", " ", text)
            query = " ".join(query.split()).strip() or text
            options = local_codex_request_options(query)
            result = ask_local_codex(
                query, timeout=180,
                allow_write=options.get("allow_write"),
                use_web=options.get("use_web"),
                use_worker=options.get("use_worker"),
            )
        return {
            "text": str(result.get("text") or result.get("reason") or "Falha no Codex local."),
            "status": status,
            "result": result,
        }

    if re.search(r"\b(status|estado|teste|testar|test)\b", lower) and re.search(
        r"\b(worker|nf-worker01|m(?:a|\u00e1)quina escrava)\b", lower
    ):
        from novelfinder.services.resource_compute_broker import ResourceComputeBroker
        broker = ResourceComputeBroker(ROOT)
        status = broker.distributed_worker_status()
        package = dict(status.get("executor_package") or {})
        update_pending = bool(package.get("update_pending"))
        if re.search(r"\b(teste|testar|test)\b", lower) and status.get("eligible"):
            result = broker.execute_cpu_task(
                {"op": "ollama", "prompt": "Responda apenas: WORKER OK"},
                allow_local_fallback=False,
            )
            ok = result.get("status") == "ACK_COMPLETE"
            message = (
                "NF-WORKER01 executou o teste remoto com sucesso."
                if ok else "NF-WORKER01 respondeu, mas o teste remoto falhou."
            )
            if update_pending:
                message += " O worker est\u00e1 operacional, mas h\u00e1 uma atualiza\u00e7\u00e3o administrativa do executor A351 pendente."
            return {
                "text": message,
                "status": status,
                "result": result,
            }
        if status.get("eligible"):
            message = "NF-WORKER01 est\u00e1 pronto e eleg\u00edvel."
            if update_pending:
                message += " Atualiza\u00e7\u00e3o administrativa do executor A351 pendente; o worker atual continua utiliz\u00e1vel."
        else:
            message = "NF-WORKER01 n\u00e3o est\u00e1 dispon\u00edvel para execu\u00e7\u00e3o agora."
        return {"text": message, "status": status}

    if re.search(r"\b(pesquise|pesquisar|procure|buscar|busque|search)\b", lower) and re.search(
        r"\b(internet|web|online|searxng)\b", lower
    ):
        from novelfinder.services.resource_compute_broker import ResourceComputeBroker
        broker = ResourceComputeBroker(ROOT)
        query = re.sub(
            r"(?i)\b(pesquise|pesquisar|procure|buscar|busque|search|na|no|internet|web|online|searxng|por|sobre)\b",
            " ", text,
        )
        query = " ".join(query.split()).strip() or text
        rows, meta = broker.search_web([query], results_per_query=5, workers=4)
        if not rows:
            return {"text": "A busca web n\u00e3o retornou resultados.", "result": {"meta": meta, "rows": []}}
        lines = []
        for item in rows[:5]:
            title = str(item.get("title") or item.get("url") or "resultado").strip()
            url = str(item.get("url") or "").strip()
            lines.append(f"- {title}" + (f" - {url}" if url else ""))
        return {"text": "Resultados da internet:\n" + "\n".join(lines), "result": {"meta": meta, "rows": rows[:5]}}

    if re.search(r"\b(status|estado|projetos?|an(?:a|\u00e1)lises?)\b", lower) and re.search(
        r"\b(projeto|novelfinder|an(?:a|\u00e1)lises?)\b", lower
    ):
        from novelfinder.services.chat_router import _tool_project_status
        result = _tool_project_status()
        rows = result.get("analyses") or []
        if not rows:
            return {"text": result.get("message") or "Nenhuma an\u00e1lise encontrada.", "result": result}
        lines = []
        for item in rows[:10]:
            item_type = str(item.get("type") or "tipo n\u00e3o informado")
            lines.append(f"- {item.get('title') or item.get('id')} ({item_type})")
        return {"text": "An\u00e1lises recentes do projeto:\n" + "\n".join(lines), "result": result}

    if re.search(r"\b(leia|ler|abra|abrir|mostre|mostrar|read|open)\b", lower) and re.search(
        r"\b(arquivo|file|c(?:o|\u00f3)digo)\b", lower
    ):
        from novelfinder.services.chat_router import _tool_read_file
        result = _tool_read_file(text)
        if not result.get("ok"):
            return {"text": str(result.get("error") or "N\u00e3o foi poss\u00edvel ler o arquivo."), "result": result}
        preview = "\n".join(str(result.get("content") or "").splitlines()[:80])
        suffix = "\n\n[pr\u00e9via limitada a 80 linhas]" if int(result.get("total_lines") or 0) > 80 else ""
        return {"text": f"Arquivo `{result.get('path')}`:\n```python\n{preview}\n```" + suffix, "result": result}

    create = r"\b(gera|gere|gerar|cria|crie|criar|faz|fa(?:c|\u00e7)a|generate|create|compose)\b"
    if re.search(r"\b(m(?:u|\u00fa)sica|music|trilha)\b", lower) and re.search(create, lower):
        match = re.search(r"(\d{1,3})\s*(segundos?|seconds?|s)\b", lower)
        duration = min(120, max(1, int(match.group(1)))) if match else 10
        mood = next((word for word in ("calm", "tense", "hopeful", "dramatic") if word in lower), "neutral")
        result = invoke_local_capability("music", {"duration_seconds": duration, "mood": mood})
        return {"text": "M\u00fasica original gerada.", "media_type": "audio",
                "media_path": result["output_path"], "media_key": "audio", "result": result}

    if re.search(r"\b(imagem|image|foto|picture|ilustra(?:c|\u00e7)(?:a|\u00e3)o)\b", lower) and re.search(
        create + r"|\b(desenha|draw)\b", lower
    ):
        adult = bool(re.search(r"\b(adulto|adult|er(?:o|\u00f3)tico|erotic|nsfw|expl(?:i|\u00ed)cito|explicit)\b", lower))
        result = invoke_local_capability("image", {"prompt": text, "adult": adult})
        return {"text": "Imagem gerada." if result.get("ok") else str(result.get("reason") or result.get("error")),
                "media_type": "image" if result.get("ok") else "", "media_path": result.get("image_path"),
                "media_key": "image", "result": result}

    if re.search(r"\b(voz|voice|fale|speak|diga|say)\b", lower) and re.search(
        create + r"|\b(fale|diga|speak|say)\b", lower
    ):
        from novelfinder.services.xtts_voice import xtts_catalog
        voices = xtts_catalog("pt-BR")
        payload = {"text": text, "language": "pt-BR"}
        if voices:
            payload["reference"] = voices[0]["voice"]
        result = invoke_local_capability("voice", payload)
        return {"text": "Voz gerada com " + str(result.get("engine") or "TTS") + "." if result.get("ok") else str(result.get("reason") or "Falha ao gerar voz."),
                "media_type": "audio" if result.get("ok") else "", "media_path": result.get("audio_path"),
                "media_key": "audio", "result": result}

    if re.search(r"\b(v(?:i|\u00ed)deo|video)\b", lower) and re.search(create, lower):
        if not media.get("image") or not media.get("audio"):
            return {"text": "Gere uma imagem e uma m\u00fasica nesta conversa antes de criar o v\u00eddeo."}
        result = invoke_local_capability("video", {"image_path": media["image"], "audio_path": media["audio"]})
        return {"text": "V\u00eddeo gerado." if result.get("ok") else "N\u00e3o foi poss\u00edvel gerar o v\u00eddeo.",
                "media_type": "video" if result.get("ok") else "", "media_path": result.get("video_path"),
                "media_key": "video", "result": result}
    return None
