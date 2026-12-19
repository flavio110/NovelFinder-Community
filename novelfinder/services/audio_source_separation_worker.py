from __future__ import annotations

import logging
import os
import sys
from pathlib import Path



def _use_directml() -> bool:
    """Use the Windows GPU provider only when the isolated runtime exposes it."""
    mode = str(os.environ.get("NOVELFINDER_AUDIO_SEPARATOR_ACCELERATOR") or "auto").strip().casefold()
    if mode in {"cpu", "off", "false", "0"}:
        return False
    try:
        import onnxruntime
        providers = set(onnxruntime.get_available_providers())
    except Exception:
        return False
    return "DmlExecutionProvider" in providers


def _use_cuda() -> bool:
    """Report CUDA only when both PyTorch and ONNX Runtime can execute it."""
    try:
        import onnxruntime
        import torch

        return bool(
            torch.cuda.is_available()
            and "CUDAExecutionProvider" in onnxruntime.get_available_providers()
        )
    except Exception:
        return False


def _provider_name(*, use_directml: bool, use_cuda: bool) -> str:
    if use_directml:
        return "directml"
    return "cuda" if use_cuda else "cpu"


def main() -> int:
    if len(sys.argv) < 5:
        print("Uso: worker.py OUTPUT_DIR STEM_MODE MODEL INPUT [INPUT ...]", file=sys.stderr)
        return 2

    output_dir = Path(sys.argv[1]).resolve()
    stem_mode = sys.argv[2].casefold()
    if stem_mode not in {"instrumental", "vocals", "both"}:
        print(f"Modo de faixa inválido: {stem_mode}", file=sys.stderr)
        return 2
    model_filename = sys.argv[3]
    inputs = [Path(item).resolve() for item in sys.argv[4:]]
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        import torch

        torch.set_num_threads(2)
        torch.set_num_interop_threads(1)
    except Exception:
        pass

    from audio_separator.separator import Separator

    model_dir = Path(os.environ.get("AUDIO_SEPARATOR_MODEL_DIR") or Path.home() / ".cache" / "audio-separator-models")
    separator = Separator(
        log_level=logging.WARNING,
        model_file_dir=str(model_dir),
        output_dir=str(output_dir),
        output_format="FLAC",
        output_single_stem=None if stem_mode == "both" else stem_mode.title(),
    )
    separator.load_model(model_filename=model_filename)
    for index, audio_path in enumerate(inputs, 1):
        print(f"NOVELFINDER_AUDIO_SEPARATOR_CHUNK={index}/{len(inputs)}", flush=True)
        roles = ("vocals", "instrumental") if stem_mode == "both" else (stem_mode,)
        output_names = {role.title(): f"chunk-{index:04d}-{role}" for role in roles}
        outputs = []
        for item in separator.separate(str(audio_path), output_names):
            returned = Path(item)
            if returned.is_absolute():
                candidates = [returned]
            else:
                candidates = [output_dir / returned, Path.cwd() / returned, output_dir / returned.name]
            outputs.append(next((candidate.resolve() for candidate in candidates if candidate.is_file()), candidates[0].resolve()))
        for role, expected_name in output_names.items():
            matches = [item for item in outputs if expected_name.casefold() in item.stem.casefold()]
            if len(matches) != 1:
                raise RuntimeError(f"Faixa {role} não identificada para o trecho {index}.")
            target = output_dir / f"chunk-{index:04d}-{role.casefold()}.flac"
            source = matches[0]
            if not source.is_file():
                raise FileNotFoundError(f"Faixa {role} retornada pelo separador não existe: {source}")
            if source != target.resolve():
                source.replace(target)
        print(f"NOVELFINDER_AUDIO_SEPARATOR_CHUNK_DONE={index}/{len(inputs)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
