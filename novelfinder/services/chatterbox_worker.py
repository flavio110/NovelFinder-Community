from __future__ import annotations
import argparse
import re
import sys
import json, time
from types import SimpleNamespace
from pathlib import Path
from chatterbox_batch_io import validate_controls, reusable, run_items, restore_default_voice


def _normalize_rate_argv(argv: list[str]) -> list[str]:
    """Keep compatibility with callers that pass a negative rate separately."""
    normalized = list(argv)
    for index in range(len(normalized) - 1):
        if normalized[index] == "--rate" and re.fullmatch(r"-\d+(?:\.\d+)?%", normalized[index + 1]):
            normalized[index:index + 2] = [f"--rate={normalized[index + 1]}"]
            break
    return normalized

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", required=False)
    parser.add_argument("--output", required=False)
    parser.add_argument("--language", required=False)
    parser.add_argument("--reference", default="")
    parser.add_argument("--rate", default="+0%")
    parser.add_argument("--exaggeration", type=float, default=0.5)
    parser.add_argument("--cfg-weight", type=float, default=0.5)
    parser.add_argument("--batch", help="JSON list of utterances; one model load per batch")
    parser.add_argument("--runtime-root", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--lock-dir", default="")
    args = parser.parse_args(_normalize_rate_argv(sys.argv[1:]))
    runtime_root = Path(args.runtime_root).resolve()
    rows = json.loads(Path(args.batch).read_text(encoding="utf-8")) if args.batch else [vars(args)]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 32:
        raise ValueError("Batch must contain 1 to 32 utterances")
    requests = []
    outputs = set()
    bank = (runtime_root / "data/voice_bank/authorized").resolve()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid utterance")
        item = {key: row.get(key, default) for key, default in
                [("text", ""), ("output", ""), ("language", ""), ("reference", ""),
                 ("rate", "+0%"), ("exaggeration", .5), ("cfg_weight", .5)]}
        if not item["text"] or len(item["text"]) > 2000 or not item["output"] or not item["language"] or (args.batch and item["language"] not in ("pt", "en")):
            raise ValueError("Invalid text, output or language")
        path = str(Path(item["output"]).resolve()).casefold()
        if path in outputs:
            raise ValueError("Duplicate output")
        outputs.add(path)
        if item["reference"]:
            ref = Path(item["reference"]).resolve()
            if not ref.is_relative_to(bank) or not ref.is_file():
                raise ValueError("Reference outside authorized bank or missing")
        validate_controls(item)
        requests.append(SimpleNamespace(**item))

    import msvcrt, time, os
    lock_path = (Path(args.lock_dir) if args.lock_dir else runtime_root / 'data/voice_bank') / 'chatterbox_inference.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    inference_lock = lock_path.open('a+b')
    if lock_path.stat().st_size == 0:
        inference_lock.write(b'0'); inference_lock.flush()
    deadline = time.monotonic() + 300
    while True:
        try:
            inference_lock.seek(0); msvcrt.locking(inference_lock.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            if time.monotonic() >= deadline:
                raise TimeoutError('Outro processo está usando o motor de clonagem')
            time.sleep(.25)
    # The OS releases the lock even if this isolated worker is terminated.
    items = [vars(item) for item in requests]
    if all(reusable(item) for item in items):
        print(json.dumps({"event": "batch_completed", "results": [{"index": i, "status": "reused"} for i in range(len(items))]}), flush=True)
        return 0
    import torch
    import soundfile as sf
    import os, re, subprocess, tempfile
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    device = os.getenv('NOVELFINDER_CHATTERBOX_DEVICE', 'cpu')
    if device not in ('cpu', 'cuda'):
        raise ValueError('Dispositivo Chatterbox inválido')
    torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))
    model_dir = runtime_root / 'models/chatterbox_v3'
    load_start = time.perf_counter()
    model = ChatterboxMultilingualTTS.from_local(model_dir, device=device, t3_model="v3")
    import copy
    default_conditionals = copy.deepcopy(model.conds)
    print(json.dumps({"event": "model_loaded", "seconds": time.perf_counter()-load_start}), flush=True)
    def render(item, staged):
        args = SimpleNamespace(**item)
        restore_default_voice(model, default_conditionals, args.reference)
        utterance_start = time.perf_counter()
        kwargs = {
            "language_id": args.language,
            "exaggeration": float(args.exaggeration),
            "cfg_weight": float(args.cfg_weight),
        }
        if args.reference:
            kwargs["audio_prompt_path"] = args.reference
        wav = model.generate(args.text, **kwargs)
        out = staged
        if not torch.isfinite(wav).all() or wav.numel() == 0:
            raise RuntimeError('Clonagem retornou áudio inválido')
        if not re.fullmatch(r'[+-]?\d+(?:\.\d+)?%', args.rate):
            raise ValueError('Taxa de fala inválida')
        factor = 1 + float(args.rate.rstrip('%')) / 100
        if not .5 <= factor <= 2:
            raise ValueError('Taxa de fala fora de 0.5–2.0')
        with tempfile.TemporaryDirectory(prefix='nf_clone_') as scratch:
            raw = Path(scratch) / 'raw.wav'
            sf.write(raw, wav.detach().cpu().squeeze(0).numpy(), model.sr, subtype='PCM_16')
            ffmpeg = runtime_root / 'venv/Lib/site-packages/imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v7.1.exe'
            subprocess.run([str(ffmpeg), '-v', 'error', '-y', '-i', str(raw), '-af', f'atempo={factor}', '-ar', '24000', '-ac', '1', '-c:a', 'pcm_s16le', str(out)], check=True, timeout=60)
        print(f"CHATTERBOX_GENERATED device={device} sr={model.sr}")
        print(json.dumps({"event": "utterance_completed", "seconds": time.perf_counter()-utterance_start}), flush=True)
    results = run_items(items, render)
    print(json.dumps({"event": "batch_completed", "results": results}), flush=True)
    return 0 if len(results) == len(items) and all(row['status'] != 'failed' for row in results) else 1

if __name__ == "__main__":
    raise SystemExit(main())
