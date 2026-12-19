from __future__ import annotations

import argparse
import contextlib
import copy
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_MKDIR_CACHE: set[str] = set()

# A1.2: imports locais devem funcionar tanto quando este arquivo
# e executado diretamente quanto quando iniciado por um cliente.
_NF_SERVICE_DIR = Path(__file__).resolve().parent
if str(_NF_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_NF_SERVICE_DIR))
from types import SimpleNamespace

from chatterbox_batch_io import (
    reusable,
    restore_default_voice,
    run_items,
    validate_controls,
)


VERSION = "A1.3-persistent-conditioning-cache"


def cpu_thread_budget(environ=None, cpu_count=None):
    """Respect inherited governor limits; never increase the four-thread cap."""
    environ = os.environ if environ is None else environ
    budget = max(1, min(4, (os.cpu_count() or 1) if cpu_count is None else cpu_count))
    for key in ('OMP_NUM_THREADS', 'OMP_THREAD_LIMIT', 'MKL_NUM_THREADS',
                'KMP_DEVICE_THREAD_LIMIT', 'KMP_ALL_THREADS'):
        try:
            limit = int(environ.get(key, '0'))
        except (ValueError, TypeError):
            continue
        if limit > 0:
            budget = min(budget, limit)
    return budget


def validate_rows(rows, runtime_root: Path):
    if not isinstance(rows, list):
        raise ValueError("rows must be a list")

    if not 1 <= len(rows) <= 32:
        raise ValueError("Expected 1 to 32 utterances")

    bank = (
        runtime_root / "data/voice_bank/authorized"
    ).resolve()

    outputs = set()
    prepared = []

    for source in rows:
        if not isinstance(source, dict):
            raise ValueError("Invalid utterance")

        item = {
            "text": str(source.get("text") or ""),
            "output": str(source.get("output") or ""),
            "language": str(source.get("language") or ""),
            "reference": str(source.get("reference") or ""),
            "rate": str(source.get("rate") or "+0%"),
            "exaggeration": float(
                source.get("exaggeration", 0.5)
            ),
            "cfg_weight": float(
                source.get("cfg_weight", 0.5)
            ),
        }

        if (
            not item["text"]
            or len(item["text"]) > 2000
            or not item["output"]
            or item["language"] not in ("pt", "en")
        ):
            raise ValueError(
                "Invalid text, output or language"
            )

        output_path = Path(item["output"]).resolve()
        output_key = str(output_path).casefold()

        if output_key in outputs:
            raise ValueError("Duplicate output")

        outputs.add(output_key)

        if item["reference"]:
            reference = Path(
                item["reference"]
            ).resolve()

            try:
                reference.relative_to(bank)
            except ValueError as exc:
                raise ValueError(
                    "Reference outside authorized voice bank"
                ) from exc

            if not reference.is_file():
                raise ValueError(
                    "Authorized voice reference missing"
                )

        validate_controls(item)
        prepared.append(item)

    return prepared


def acquire_inference_lock(runtime_root: Path):
    import msvcrt

    path = (
        runtime_root
        / "data/voice_bank/chatterbox_inference.lock"
    )

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    handle = path.open("a+b")

    if path.stat().st_size == 0:
        handle.write(b"0")
        handle.flush()

    deadline = time.monotonic() + 300.0

    while True:
        try:
            handle.seek(0)

            msvcrt.locking(
                handle.fileno(),
                msvcrt.LK_NBLCK,
                1,
            )

            return handle

        except OSError:
            if time.monotonic() >= deadline:
                handle.close()

                raise TimeoutError(
                    "Timeout waiting for Chatterbox inference lock"
                )

            time.sleep(0.20)


def release_inference_lock(handle):
    import msvcrt

    try:
        handle.seek(0)

        msvcrt.locking(
            handle.fileno(),
            msvcrt.LK_UNLCK,
            1,
        )

    finally:
        handle.close()


def main() -> int:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--runtime-root",
        required=True,
    )

    args = parser.parse_args()

    root = Path(
        args.runtime_root
    ).resolve()

    # IMPORTS PESADOS SOMENTE QUANDO O WORKER REALMENTE INICIA.
    import torch
    import soundfile as sf

    from chatterbox.mtl_tts import (
        ChatterboxMultilingualTTS,
    )

    device = str(
        os.getenv(
            "NOVELFINDER_CHATTERBOX_DEVICE",
            "cpu",
        )
    ).strip().casefold()

    if device not in ("cpu", "cuda"):
        raise ValueError(
            "Invalid Chatterbox device"
        )

    torch.set_num_threads(cpu_thread_budget())

    model_dir = (
        root / "models/chatterbox_v3"
    )

    load_started = time.perf_counter()

    # PONTO PRINCIPAL:
    # UMA carga do modelo para toda a vida do worker.
    # stdout fica reservado exclusivamente ao protocolo JSON.
    with contextlib.redirect_stdout(sys.stderr):
        model = (
            ChatterboxMultilingualTTS.from_local(
                model_dir,
                device=device,
                t3_model="v3",
            )
        )

    default_conditionals = copy.deepcopy(
        model.conds
    )

    # A1.3:
    # The authorized synthetic/reference voice is converted into
    # Chatterbox Conditionals only once per reference/model revision.
    #
    # Hot path:
    #   same voice -> keep model.conds resident
    #
    # Cold/restart path:
    #   load the prepared Conditionals from local disk cache
    #
    # The text waveform remains independently cached by the existing
    # dubbing layer; this cache stores only voice conditioning.
    conditioning_cache_dir = (
        root
        / "data"
        / "voice_bank"
        / "conditioning_cache_v1"
    )

    conditioning_cache_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    conditioning_state = {
        "active_key": None,
        "prepared": 0,
        "disk_loaded": 0,
        "hot_reused": 0,
        "reference_sha": {},
    }

    conditioning_class = (
        type(default_conditionals)
        if default_conditionals is not None
        else None
    )

    def _conditioning_sha256(path):
        import hashlib

        digest = hashlib.sha256()

        with Path(path).open("rb") as stream:
            for block in iter(
                lambda: stream.read(1024 * 1024),
                b"",
            ):
                digest.update(block)

        return digest.hexdigest()

    def _conditioning_model_revision():
        import hashlib

        rows = []

        for name in (
            "t3_mtl23ls_v3.safetensors",
            "ve.pt",
            "s3gen.pt",
        ):
            path = model_dir / name

            if not path.is_file():
                continue

            stat = path.stat()

            rows.append(
                "|".join(
                    (
                        name,
                        str(int(stat.st_size)),
                        str(int(stat.st_mtime_ns)),
                    )
                )
            )

        return hashlib.sha256(
            "\n".join(rows).encode("utf-8")
        ).hexdigest()[:20]

    conditioning_model_revision = (
        _conditioning_model_revision()
    )

    def _activate_conditioning(
        reference,
        exaggeration,
    ):
        nonlocal conditioning_class

        selected = str(reference or "").strip()

        if not selected:
            if conditioning_state["active_key"] is not None:
                model.conds = copy.deepcopy(
                    default_conditionals
                )

                conditioning_state["active_key"] = None

            return "default"

        path = Path(selected).resolve()
        stat = path.stat()

        stat_key = "|".join(
            (
                str(path).casefold(),
                str(int(stat.st_size)),
                str(int(stat.st_mtime_ns)),
            )
        )

        reference_sha = (
            conditioning_state["reference_sha"].get(
                stat_key
            )
        )

        if not reference_sha:
            reference_sha = _conditioning_sha256(
                path
            )

            conditioning_state["reference_sha"][
                stat_key
            ] = reference_sha

        active_key = (
            reference_sha
            + "|"
            + conditioning_model_revision
        )

        if (
            conditioning_state["active_key"]
            == active_key
        ):
            conditioning_state["hot_reused"] += 1
            return "hot"

        cache_path = (
            conditioning_cache_dir
            / (
                reference_sha
                + "_"
                + conditioning_model_revision
                + ".pt"
            )
        )

        loaded = False

        if (
            cache_path.is_file()
            and conditioning_class is not None
            and hasattr(conditioning_class, "load")
        ):
            try:
                model.conds = conditioning_class.load(
                    cache_path,
                    map_location=model.device,
                ).to(model.device)

                conditioning_state["disk_loaded"] += 1
                loaded = True

            except Exception as exc:
                print(
                    json.dumps(
                        {
                            "event":
                                "conditioning_cache_load_failed",
                            "reference":
                                path.name,
                            "error":
                                type(exc).__name__
                                + ": "
                                + str(exc)[:300],
                        }
                    ),
                    file=sys.stderr,
                    flush=True,
                )

        if not loaded:
            model.prepare_conditionals(
                str(path),
                exaggeration=float(exaggeration),
            )

            if conditioning_class is None:
                conditioning_class = type(
                    model.conds
                )

            conditioning_state["prepared"] += 1

            if hasattr(model.conds, "save"):
                temporary = cache_path.with_name(
                    cache_path.name
                    + "."
                    + str(os.getpid())
                    + ".tmp"
                )

                try:
                    model.conds.save(temporary)
                    os.replace(
                        temporary,
                        cache_path,
                    )

                except Exception as exc:
                    print(
                        json.dumps(
                            {
                                "event":
                                    "conditioning_cache_save_failed",
                                "reference":
                                    path.name,
                                "error":
                                    type(exc).__name__
                                    + ": "
                                    + str(exc)[:300],
                            }
                        ),
                        file=sys.stderr,
                        flush=True,
                    )

                finally:
                    try:
                        temporary.unlink(
                            missing_ok=True
                        )
                    except OSError:
                        pass

        conditioning_state["active_key"] = (
            active_key
        )

        print(
            json.dumps(
                {
                    "event":
                        (
                            "conditioning_cache_loaded"
                            if loaded
                            else
                            "conditioning_cache_prepared"
                        ),
                    "reference":
                        path.name,
                    "prepared":
                        conditioning_state["prepared"],
                    "disk_loaded":
                        conditioning_state["disk_loaded"],
                    "hot_reused":
                        conditioning_state["hot_reused"],
                }
            ),
            file=sys.stderr,
            flush=True,
        )

        return (
            "disk"
            if loaded
            else "prepared"
        )

    print(
        json.dumps(
            {
                "event": "persistent_ready",
                "version": VERSION,
                "pid": os.getpid(),
                "device": device,
                "model_load_seconds": round(
                    time.perf_counter()
                    - load_started,
                    3,
                ),
            }
        ),
        file=sys.stderr,
        flush=True,
    )

    def render(item, staged):
        ns = SimpleNamespace(**item)

        _activate_conditioning(
            ns.reference,
            float(ns.exaggeration),
        )

        kwargs = {
            "language_id": ns.language,
            "exaggeration": float(
                ns.exaggeration
            ),
            "cfg_weight": float(
                ns.cfg_weight
            ),
        }

        started = time.perf_counter()

        # A1.3: audio_prompt_path is deliberately omitted here.
        # _activate_conditioning() already prepared or restored
        # model.conds for the authorized reference.
        wav = model.generate(
            ns.text,
            **kwargs,
        )

        if (
            wav.numel() == 0
            or not torch.isfinite(wav).all()
        ):
            raise RuntimeError(
                "Invalid Chatterbox audio"
            )

        samples = (
            wav.detach()
            .cpu()
            .squeeze(0)
            .numpy()
        )

        factor = (
            1.0
            + float(
                str(ns.rate).rstrip("%")
            ) / 100.0
        )

        if (
            not math.isfinite(factor)
            or factor < 0.5
            or factor > 2.0
        ):
            raise ValueError(
                "Invalid speech rate"
            )

        staged = Path(staged)

        _cpw_pd = str(staged.parent)
        if _cpw_pd not in _MKDIR_CACHE:
            staged.parent.mkdir(parents=True, exist_ok=True)
            _MKDIR_CACHE.add(_cpw_pd)

        # Fast path:
        # sem alteração de velocidade,
        # evita subprocesso FFmpeg.
        if (
            abs(factor - 1.0) < 0.000001
            and int(model.sr) == 24000
        ):
            sf.write(
                staged,
                samples,
                24000,
                subtype="PCM_16",
            )

        else:
            with tempfile.TemporaryDirectory(
                prefix="nf_persistent_tts_"
            ) as folder:

                raw = (
                    Path(folder) / "raw.wav"
                )

                sf.write(
                    raw,
                    samples,
                    int(model.sr),
                    subtype="PCM_16",
                )

                ffmpeg = (
                    root
                    / "venv/Lib/site-packages/"
                      "imageio_ffmpeg/binaries/"
                      "ffmpeg-win-x86_64-v7.1.exe"
                )

                subprocess.run(
                    [
                        str(ffmpeg),
                        "-v",
                        "error",
                        "-y",
                        "-i",
                        str(raw),
                        "-af",
                        f"atempo={factor}",
                        "-ar",
                        "24000",
                        "-ac",
                        "1",
                        "-c:a",
                        "pcm_s16le",
                        str(staged),
                    ],
                    check=True,
                    timeout=60,
                )

        print(
            json.dumps(
                {
                    "event":
                        "utterance_completed",
                    "seconds": round(
                        time.perf_counter()
                        - started,
                        3,
                    ),
                }
            ),
            file=sys.stderr,
            flush=True,
        )

    # --------------------------------------------------------------
    # PROTOCOLO PERSISTENTE
    # --------------------------------------------------------------

    for line in sys.stdin:
        line = line.strip()

        if not line:
            continue

        request_id = None

        try:
            request = json.loads(line)

            request_id = request.get("id")
            operation = request.get("op")

            if operation == "ping":
                print(
                    json.dumps(
                        {
                            "id": request_id,
                            "ok": True,
                            "event": "pong",
                            "pid": os.getpid(),
                            "version": VERSION,
                        }
                    ),
                    flush=True,
                )
                continue

            if operation == "shutdown":
                print(
                    json.dumps(
                        {
                            "id": request_id,
                            "ok": True,
                            "event": "shutdown",
                        }
                    ),
                    flush=True,
                )
                return 0

            if operation != "batch":
                raise ValueError(
                    "Unknown operation"
                )

            rows = validate_rows(
                request.get("rows"),
                root,
            )

            reused = sum(
                1
                for item in rows
                if reusable(item)
            )

            if reused == len(rows):
                print(
                    json.dumps(
                        {
                            "id": request_id,
                            "ok": True,
                            "event":
                                "batch_completed",
                            "batch_size":
                                len(rows),
                            "reused": reused,
                            "generated": 0,
                            "pid": os.getpid(),
                        }
                    ),
                    flush=True,
                )

                continue

            lock = acquire_inference_lock(
                root
            )

            try:
                # stdout exclusivo para protocolo JSON.
                with contextlib.redirect_stdout(
                    sys.stderr
                ):
                    results = run_items(
                        rows,
                        render,
                    )

            finally:
                release_inference_lock(
                    lock
                )

            failed = [
                result
                for result in results
                if result.get("status")
                == "failed"
            ]

            print(
                json.dumps(
                    {
                        "id": request_id,
                        "ok": not failed,
                        "event":
                            "batch_completed",
                        "batch_size":
                            len(rows),
                        "results": results,
                        "pid": os.getpid(),
                    }
                ),
                flush=True,
            )

        except BaseException as exc:
            print(
                json.dumps(
                    {
                        "id": request_id,
                        "ok": False,
                        "error_type":
                            type(exc).__name__,
                        "error":
                            str(exc)[:3000],
                        "pid": os.getpid(),
                    }
                ),
                flush=True,
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
