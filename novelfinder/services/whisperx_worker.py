"""Worker WhisperX — roda SOMENTE no ambiente isolado ``.venv_whisperx``.

Importável no ambiente principal (sem ``whisperx`` instalado) porque todo
import pesado é preguiçoso, dentro das funções. O motor principal
(``whisperx_engine.py``) chama este arquivo como subprocesso:

    .venv_whisperx\\Scripts\\python.exe whisperx_worker.py --probe
    .venv_whisperx\\Scripts\\python.exe whisperx_worker.py \
        --input audio.wav --output-json resultado.json --model small

Etapas: transcrição batched (faster-whisper via WhisperX) -> alinhamento
forçado wav2vec2 palavra-a-palavra -> diarização opcional (só com
``--diarize`` e token Hugging Face em ``HF_TOKEN``; o modelo pyannote de
diarização é gated). Sem ``--diarize`` nenhum token/cadastro é exigido:
o VAD pyannote padrão do WhisperX vem embutido no pacote.
"""

from __future__ import annotations

import argparse
import gc
import inspect
import json
import os
import sys
from pathlib import Path
from typing import Any


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    if isinstance(value, float):
        return value
    item = getattr(value, "item", None)
    if callable(item):
        try:
            return _jsonable(item())
        except Exception:
            pass
    return str(value)


def probe() -> dict[str, Any]:
    """Versões/disponibilidade sem carregar modelo algum."""
    payload: dict[str, Any] = {"available": False, "python": sys.version.split()[0]}
    try:
        import torch
        import whisperx

        try:
            from importlib.metadata import version as _pkg_version

            whisperx_version = _pkg_version("whisperx")
        except Exception:
            whisperx_version = getattr(whisperx, "__version__", None)
        payload.update(
            {
                "available": True,
                "whisperx_version": whisperx_version,
                "torch_version": getattr(torch, "__version__", None),
                "cuda_available": bool(torch.cuda.is_available()),
            }
        )
        try:
            import faster_whisper

            payload["faster_whisper_version"] = getattr(faster_whisper, "__version__", None)
        except Exception:
            payload["faster_whisper_version"] = None
    except Exception as exc:
        payload["reason"] = f"{type(exc).__name__}: {exc}"
    return payload


def _resolve_device(requested: str) -> str:
    if requested and requested != "auto":
        return requested
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def _free_gpu() -> None:
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def transcribe(args: argparse.Namespace) -> dict[str, Any]:
    import whisperx

    device = _resolve_device(args.device)
    compute_type = args.compute_type or ("float16" if device == "cuda" else "int8")
    batch_size = args.batch_size or (4 if device == "cuda" else 4)
    load_kwargs: dict[str, Any] = {"compute_type": compute_type}
    params = inspect.signature(whisperx.load_model).parameters
    if "vad_method" in params:
        load_kwargs["vad_method"] = args.vad_method
    if args.language and "language" in params:
        load_kwargs["language"] = args.language
    model = whisperx.load_model(args.model, device, **load_kwargs)
    audio = whisperx.load_audio(str(args.input))
    transcribe_kwargs: dict[str, Any] = {"batch_size": batch_size}
    if args.language:
        transcribe_kwargs["language"] = args.language
    result = model.transcribe(audio, **transcribe_kwargs)
    language = str(result.get("language") or args.language or "unknown")
    del model
    _free_gpu()

    aligned = False
    if not args.no_align:
        align_kwargs: dict[str, Any] = {"language_code": language, "device": device}
        if args.align_model:
            align_kwargs["model_name"] = args.align_model
        model_a, metadata = whisperx.load_align_model(**align_kwargs)
        result = whisperx.align(
            result["segments"],
            model_a,
            metadata,
            audio,
            device,
            return_char_alignments=False,
        )
        aligned = True
        del model_a
        _free_gpu()

    if args.diarize:
        token = (
            os.environ.get("NOVELFINDER_WHISPERX_HF_TOKEN")
            or os.environ.get("HF_TOKEN")
            or ""
        ).strip()
        if not token:
            raise RuntimeError(
                "Diarização pedida sem token: defina HF_TOKEN (modelo pyannote "
                "gated) ou rode sem --diarize."
            )
        try:
            from whisperx.diarize import DiarizationPipeline
        except ImportError:  # versões antigas expõem no pacote raiz
            from whisperx import DiarizationPipeline  # type: ignore[attr-defined]

        diarize_params = inspect.signature(DiarizationPipeline.__init__).parameters
        pipeline_kwargs: dict[str, Any] = {"device": device}
        if "token" in diarize_params:
            pipeline_kwargs["token"] = token
        elif "use_auth_token" in diarize_params:
            pipeline_kwargs["use_auth_token"] = token
        if args.diarize_model and "model_name" in diarize_params:
            pipeline_kwargs["model_name"] = args.diarize_model
        diarize_model = DiarizationPipeline(**pipeline_kwargs)
        diarize_kwargs: dict[str, Any] = {}
        if args.min_speakers:
            diarize_kwargs["min_speakers"] = args.min_speakers
        if args.max_speakers:
            diarize_kwargs["max_speakers"] = args.max_speakers
        diarize_segments = diarize_model(audio, **diarize_kwargs)
        result = whisperx.assign_word_speakers(diarize_segments, result)
        del diarize_model
        _free_gpu()

    versions = probe()
    return {
        "engine": "whisperx",
        "language": language,
        "segments": _jsonable(result.get("segments") or []),
        "aligned": aligned,
        "diarization_enabled": bool(args.diarize),
        "device": device,
        "compute_type": compute_type,
        "batch_size": batch_size,
        "model": args.model,
        "whisperx_version": versions.get("whisperx_version"),
        "torch_version": versions.get("torch_version"),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Worker WhisperX isolado do NovelFinder")
    parser.add_argument("--probe", action="store_true", help="só reporta versões e sai")
    parser.add_argument("--input", type=Path, help="arquivo de áudio/vídeo")
    parser.add_argument("--output-json", type=Path, help="JSON de resultado")
    parser.add_argument("--model", default="small")
    parser.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"])
    parser.add_argument("--compute-type", default=None)
    parser.add_argument("--language", default=None, help="ex.: pt (padrão: detectar)")
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument("--vad-method", default="pyannote", choices=["pyannote", "silero"])
    parser.add_argument("--align-model", default=None)
    parser.add_argument("--no-align", action="store_true", help="pula o alinhamento palavra-a-palavra")
    parser.add_argument("--diarize", action="store_true", help="diarização opcional (exige HF_TOKEN)")
    parser.add_argument("--diarize-model", default=None)
    parser.add_argument("--min-speakers", type=int, default=None)
    parser.add_argument("--max-speakers", type=int, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.probe:
        print(json.dumps(probe(), ensure_ascii=False))
        return 0
    if not args.input or not args.output_json:
        print("--input e --output-json são obrigatórios sem --probe", file=sys.stderr)
        return 2
    result = transcribe(args)
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(
        json.dumps(result, ensure_ascii=False), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "language": result["language"],
                "segment_count": len(result["segments"]),
                "aligned": result["aligned"],
                "device": result["device"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
