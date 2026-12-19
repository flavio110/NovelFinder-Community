"""Local (non-cloud) translation engines: Argos Translate (offline, CPU,
lightweight) and M2M100/NLLB (via transformers+torch, heavier, GPU-friendly).

translate_segments() in translation.py tries these before ever touching an
AI client — each status/translate function degrades honestly to
"not available" when the needed package or model isn't installed, letting
the caller fall through to the next engine.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import time
from typing import Callable
import gc
import sys
import threading
from functools import wraps
import importlib.util
import re
from typing import Any, Optional

_LANGUAGE_ALIASES = {"pt-BR": "pt", "en-US": "en", "zh-CN": "zh", "zh-Hans": "zh", "auto": "en"}

_SCRIPT_PATTERNS = (
    ("ja", re.compile(r"[぀-ヿ]")),
    ("ko", re.compile(r"[가-힯]")),
    ("zh", re.compile(r"[㐀-鿿豈-﫿]")),
    ("ru", re.compile(r"[Ѐ-ӿ]")),
)
_LATIN_STOPWORDS = {
    "pt": {"que", "não", "você", "ele", "ela", "isso", "uma", "para", "com", "como", "mas", "muito", "está", "são", "dos", "das"},
    "es": {"que", "no", "usted", "él", "ella", "eso", "una", "para", "con", "como", "pero", "muy", "está", "son", "los", "las", "del"},
    "en": {"the", "you", "he", "she", "it", "that", "this", "with", "for", "and", "but", "not", "is", "are", "was", "what", "of", "to"},
}


def _short_code(language: str) -> str:
    return _LANGUAGE_ALIASES.get(language, language.split("-")[0].casefold())


def detect_source_language_code(texts: list[str]) -> str:
    """Model language code for a batch whose source is "auto" (the full
    automatic cycle always translates from "auto"). M2M100 and Argos need the
    real source code — told a Chinese transcript is English, M2M100 produces
    garbage. Scripts decide first (kana before Han, since Japanese mixes
    both); Latin text is settled by a small stopword vote, defaulting to
    English as before."""
    joined = " ".join(str(text or "") for text in texts)
    counts = {code: len(pattern.findall(joined)) for code, pattern in _SCRIPT_PATTERNS}
    latin = len(re.findall(r"[A-Za-zÀ-ÿ]", joined))
    if counts["ja"] and counts["ja"] * 10 >= counts["zh"]:
        return "ja"
    script, amount = max(((code, counts[code]) for code in ("ko", "zh", "ru")), key=lambda item: item[1])
    if amount and amount >= latin * 0.25:
        return script
    words = re.findall(r"[a-zà-ÿ]+", joined.casefold())
    votes = {code: sum(1 for word in words if word in stopwords) for code, stopwords in _LATIN_STOPWORDS.items()}
    best = max(votes, key=lambda code: votes[code])
    return best if votes[best] > votes["en"] else "en"


def _source_code(source_language: str, texts: list[str]) -> str:
    if str(source_language or "").strip().casefold() == "auto":
        return detect_source_language_code(texts)
    return _short_code(source_language)


def argos_status(source_language: str = "", target_language: str = "", *,
                 defer_runtime: bool = False) -> dict[str, Any]:
    if importlib.util.find_spec("argostranslate") is None:
        return {"available": False, "engine": "argos", "reason": "package_missing"}
    if defer_runtime:
        return {"engine": "argos", "available": None, "reason": "deferred_until_worker"}
    try:
        from novelfinder.services.argos_offline_runtime import ensure_argos_offline
        ensure_argos_offline()
        import argostranslate.translate as argos_translate
        installed = list(argos_translate.get_installed_languages() or [])
    except Exception as exc:
        return {"available": False, "engine": "argos", "reason": "runtime_error", "error": str(exc)}
    if not installed:
        return {"available": False, "engine": "argos", "reason": "no_language_packages"}
    if source_language and target_language:
        source_code = _short_code(source_language)
        target_code = _short_code(target_language)
        source = next((item for item in installed if str(getattr(item, "code", "")) == source_code), None)
        target = next((item for item in installed if str(getattr(item, "code", "")) == target_code), None)
        if source is None or target is None:
            return {"available": False, "engine": "argos", "reason": "language_pair_missing", "source": source_code, "target": target_code}
        try:
            translation = source.get_translation(target)
        except Exception:
            translation = None
        if translation is None:
            return {"available": False, "engine": "argos", "reason": "language_pair_missing", "source": source_code, "target": target_code}
    return {"available": True, "engine": "argos"}


def m2m100_status() -> dict[str, Any]:
    available = importlib.util.find_spec("transformers") is not None and importlib.util.find_spec("torch") is not None
    return {"available": available, "engine": "m2m100"}


def translate_argos_batch(
    texts: list[str],
    *,
    source_language: str,
    target_language: str,
    on_start: Callable[[int], None] | None = None,
    on_result: Callable[[int, str], None] | None = None,
    on_error: Callable[[int, Exception], None] | None = None,
) -> list[str]:
    from novelfinder.services.argos_offline_runtime import ensure_argos_offline

    ensure_argos_offline()
    import argostranslate.translate as argos_translate
    if on_start is not None:
        status = argos_status(_source_code(source_language, texts), target_language)
        if status.get("available") is not True:
            raise RuntimeError("ARGOS_LOCAL_PAIR_UNAVAILABLE")

    source_code = _source_code(source_language, texts)
    target_code = _short_code(target_language)
    values: list[str] = []
    for index, text in enumerate(texts):
        if on_start is not None:
            on_start(index)
        try:
            value = str(argos_translate.translate(text, source_code, target_code) or "")
        except Exception as exc:
            if on_error is None:
                raise
            on_error(index, exc)
            values.append("")
            continue
        values.append(value)
        if on_result is not None:
            on_result(index, value)
    return values


class ArgosBatchFailure(RuntimeError):
    """A failed Argos batch carrying any item results received before failure."""

    def __init__(self, message: str, *, completed_values: dict[int, str] | None = None) -> None:
        super().__init__(message)
        self.completed_values = dict(completed_values or {})


class ArgosBatchTimeout(TimeoutError):
    """An Argos worker timeout that keeps successfully streamed item results."""

    def __init__(
        self,
        message: str,
        *,
        completed_values: dict[int, str] | None = None,
        timed_out_index: int | None = None,
    ) -> None:
        super().__init__(message)
        self.completed_values = dict(completed_values or {})
        self.timed_out_index = timed_out_index


_ARGOS_START_TIMEOUT = 90.0
_ARGOS_BATCH_TIMEOUT = 300.0

# This entry point runs only in the child. Restrict the local translator to
# its installed packages, including when the desktop has a different default.
_ARGOS_ENTRY = """
import os, sys, runpy
def offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        raise PermissionError("ARGOS_OFFLINE_ONLY")
sys.addaudithook(offline)
sys.path.insert(0, os.getcwd())
runpy.run_module("novelfinder.services.argos_translation_worker", run_name="__main__")
"""


def _argos_io(process, request, events, max_events):
    """Keep both pipe operations off the caller's deadline loop."""
    def send():
        try:
            process.stdin.write(request)
            process.stdin.close()
        except (ValueError, OSError, UnicodeError):
            events.put(None)

    def receive():
        try:
            for index, line in enumerate(process.stdout):
                if index >= max_events or len(line) > 1_000_000:
                    break
                events.put(line)
        except (ValueError, OSError, UnicodeError):
            pass
        finally:
            events.put(None)

    return [threading.Thread(target=fn, daemon=True, name="argos-" + fn.__name__)
            for fn in (send, receive)]


def translate_argos_batch_bounded(
    texts: list[str], *, source_language: str, target_language: str,
    on_partial: Callable[[int, str], None] | None = None,
    on_progress: Callable[[int, str], None] | None = None,
) -> list[str]:
    """Run the local model in a disposable process and verify indexed results."""
    from pathlib import Path
    from novelfinder.services import worker_health_process as ownership

    values = [str(text or "") for text in texts]
    if not values:
        return []
    request = json.dumps(dict(texts=values, source_language=source_language,
                              target_language=target_language), ensure_ascii=False)
    events = queue.Queue()
    complete = {}
    failed = set()
    process = job = response = active = None
    threads = []
    started = time.monotonic()
    deadline = started + _ARGOS_START_TIMEOUT
    hard_limit = started + _ARGOS_BATCH_TIMEOUT
    try:
        options = {"close_fds": True}
        if os.name == "nt":
            job = ownership._WindowsJob()
            options["creationflags"] = subprocess.CREATE_NO_WINDOW | 0x4
        else:
            options["start_new_session"] = True
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c", _ARGOS_ENTRY],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", cwd=str(Path(__file__).resolve().parents[2]),
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "ARGOS_MODEL_PROVIDER": "OPENNMT",
                 "ARGOS_CHUNK_TYPE": "STANZA", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"},
            **options,
        )
        if job is not None and getattr(process, "_handle", None) is not None:
            job.attach_and_resume(process)
        if process.stdin is None or process.stdout is None:
            raise ArgosBatchFailure("ARGOS_WORKER_STDIN_UNAVAILABLE")
        threads = _argos_io(process, request, events, 4 * len(values) + 32)
        for thread in threads:
            thread.start()
        while True:
            remaining = min(deadline, hard_limit) - time.monotonic()
            if remaining <= 0:
                raise ArgosBatchTimeout("ARGOS_ITEM_TIMEOUT", completed_values=complete,
                                        timed_out_index=active)
            try:
                line = events.get(timeout=min(remaining, 0.5))
            except queue.Empty:
                continue
            if line is None:
                break
            try:
                event = json.loads(line)
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind in ("complete", "failure"):
                response = event
                break
            if kind not in ("start", "item", "item_error"):
                continue
            i = event.get("index")
            if type(i) is not int or not 0 <= i < len(values):
                raise ArgosBatchFailure("ARGOS_WORKER_INVALID_INDEX", completed_values=complete)
            if i in complete or i in failed or (active is not None and (kind == "start" or i != active)):
                complete.pop(i, None)
                raise ArgosBatchFailure("ARGOS_WORKER_CONFLICT", completed_values=complete)
            if kind == "start":
                active = i
                deadline = time.monotonic() + min(120.0, max(45.0, 30.0 + len(values[i]) / 40.0))
                progress = "working"
            else:
                text = event.get("value")
                if kind == "item" and isinstance(text, str) and text.strip():
                    complete[i] = text
                    progress = "completed"
                else:
                    failed.add(i)
                    progress = "failed"
                active = None
                deadline = time.monotonic() + _ARGOS_START_TIMEOUT
            if on_progress is not None:
                on_progress(i, progress)
        try:
            rc = process.wait(timeout=5.0)
        except subprocess.TimeoutExpired as exc:
            raise ArgosBatchTimeout("ARGOS_WORKER_EXIT_TIMEOUT", completed_values=complete,
                                    timed_out_index=active) from exc
        if rc != 0 or not response or response.get("type") != "complete" or response.get("ok") is not True:
            raise ArgosBatchFailure("ARGOS_WORKER_FAILURE", completed_values=complete)
        result = response.get("values")
        if not isinstance(result, list) or len(result) != len(values):
            raise ArgosBatchFailure("ARGOS_WORKER_INVALID_RESPONSE", completed_values=complete)
        for i, text in enumerate(result):
            if (i in failed or not isinstance(text, str) or not text.strip()
                    or (i in complete and text != complete[i])):
                complete.pop(i, None)
            else:
                complete[i] = text
        if len(complete) != len(values):
            code = "ARGOS_PARTIAL_BATCH" if complete else "ARGOS_WORKER_NO_RESULTS"
            raise ArgosBatchFailure(code, completed_values=complete)
    except ArgosBatchTimeout:
        raise
    except (OSError, UnicodeError) as exc:
        raise ArgosBatchFailure("ARGOS_WORKER_IO_ERROR", completed_values=complete) from exc
    finally:
        clean = True
        try:
            if process is not None and process.poll() is None:
                ownership._stop_owned(process, job)
                process.wait(timeout=3.0)
        except (OSError, subprocess.TimeoutExpired):
            clean = False
        finally:
            if job is not None:
                job.close()
                clean = clean and job.cleanup_confirmed
        for thread in threads:
            if thread.ident is not None:
                thread.join(timeout=1.0)
                clean = clean and not thread.is_alive()
        if process is not None and clean:
            for stream in (process.stdin, process.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
        if not clean:
            raise ArgosBatchFailure("ARGOS_WORKER_CLEANUP", completed_values=complete)
    if on_partial is not None:
        for i, text in sorted(complete.items()):
            on_partial(i, text)
    return result


_M2M100_MODEL_NAME = "facebook/m2m100_418M"
_m2m100_cache: dict[str, Any] = {}
_m2m100_lock = threading.Lock()
_nllb_lock = threading.Lock()


def _serialized_batch(lock):
    # The tokenizer's source language and a model's device can change mid-batch.
    def decorate(translate):
        @wraps(translate)
        def guarded(*args, **kwargs):
            with lock:
                return translate(*args, **kwargs)
        return guarded
    return decorate


def release_idle_translation_models() -> bool:
    """Drop only in-process, idle translator caches. Never wait for a batch."""
    released = used_cuda = False
    for lock, cache in ((_m2m100_lock, _m2m100_cache), (_nllb_lock, _nllb_cache)):
        if not lock.acquire(blocking=False):
            continue
        try:
            if cache:
                used_cuda |= cache.get("device") == "cuda"
                cache.clear()
                released = True
        finally:
            lock.release()
    if released:
        gc.collect()
        if used_cuda:
            torch = sys.modules.get("torch")
            if torch is not None:
                try:
                    torch.cuda.empty_cache()
                except (AttributeError, RuntimeError, OSError):
                    pass
    return released


def unload_m2m100_model() -> bool:
    """Drop only the in-process M2M100 cache; never wait for a batch."""
    if not _m2m100_lock.acquire(blocking=False):
        return False
    try:
        if not _m2m100_cache:
            return False
        used_cuda = _m2m100_cache.get("device") == "cuda"
        _m2m100_cache.clear()
    finally:
        _m2m100_lock.release()
    gc.collect()
    if used_cuda:
        torch = sys.modules.get("torch")
        if torch is not None:
            try:
                torch.cuda.empty_cache()
            except (AttributeError, RuntimeError, OSError):
                pass
    return True


def _load_m2m100():
    if "model" in _m2m100_cache:
        return _m2m100_cache["model"], _m2m100_cache["tokenizer"]

    import os
    import torch
    from transformers import M2M100ForConditionalGeneration, M2M100Tokenizer

    tokenizer = M2M100Tokenizer.from_pretrained(_M2M100_MODEL_NAME, local_files_only=True)
    model = M2M100ForConditionalGeneration.from_pretrained(_M2M100_MODEL_NAME, local_files_only=True)
    device = "cpu"
    dtype = "float32"

    requested = str(os.getenv("NOVELFINDER_M2M100_DEVICE", "auto") or "auto").strip().casefold()
    allow_cuda = requested in {"auto", "cuda", "gpu"}
    if allow_cuda and torch.cuda.is_available():
        try:
            props = torch.cuda.get_device_properties(0)
            total_gb = float(props.total_memory) / (1024 ** 3)
            # 418M parameters fit comfortably in FP16 on a 4 GB card for the
            # small subtitle batches NovelFinder uses. Leave a safety margin.
            if total_gb >= 3.2:
                model = model.half().to("cuda")
                device = "cuda"
                dtype = "float16"
        except Exception:
            try:
                model = model.to("cpu").float()
            except Exception:
                pass
            device = "cpu"
            dtype = "float32"

    model.eval()
    _m2m100_cache["model"] = model
    _m2m100_cache["tokenizer"] = tokenizer
    _m2m100_cache["device"] = device
    _m2m100_cache["dtype"] = dtype
    return model, tokenizer

@_serialized_batch(_m2m100_lock)
def translate_m2m100_batch(texts: list[str], *, source_language: str, target_language: str, beam_size: int = 3) -> list[str]:
    import torch

    model, tokenizer = _load_m2m100()
    requested_source = _source_code(source_language, texts)

    def _generate_once(active_model, tensors):
        device = str(_m2m100_cache.get("device") or "cpu")
        if device == "cuda":
            tensors = {key: value.to("cuda", non_blocking=True) for key, value in tensors.items()}
        input_tokens = int(tensors.get("input_ids").shape[-1]) if tensors.get("input_ids") is not None else 64
        # Translation output should be roughly comparable to source length.
        # A bounded budget prevents malformed subtitles from keeping beam search
        # busy for minutes while still leaving ample room for language expansion.
        max_new_tokens = min(320, max(32, int(input_tokens * 1.75) + 24))
        with torch.inference_mode():
            return active_model.generate(
                **tensors,
                forced_bos_token_id=tokenizer.get_lang_id(_short_code(target_language)),
                num_beams=max(1, int(beam_size)),
                max_new_tokens=max_new_tokens,
                early_stopping=bool(int(beam_size) > 1),
            )

    def _fallback_model_to_cpu():
        nonlocal model
        try:
            model = model.to("cpu").float()
            torch.cuda.empty_cache()
        except Exception:
            from transformers import M2M100ForConditionalGeneration
            model = M2M100ForConditionalGeneration.from_pretrained(
                _M2M100_MODEL_NAME, local_files_only=True
            )
            model.eval()
        _m2m100_cache["model"] = model
        _m2m100_cache["device"] = "cpu"
        _m2m100_cache["dtype"] = "float32"

    def _translate_chunk(chunk: list[str]) -> list[str]:
        if not chunk:
            return []
        tokenizer.src_lang = requested_source
        encoded = tokenizer(chunk, return_tensors="pt", padding=True, truncation=True)
        try:
            generated = _generate_once(model, encoded)
            return tokenizer.batch_decode(generated.detach().cpu(), skip_special_tokens=True)
        except RuntimeError as exc:
            device = str(_m2m100_cache.get("device") or "")
            message = str(exc).casefold()
            cuda_failure = (
                device == "cuda"
                and (
                    "out of memory" in message
                    or "cuda" in message
                    or "cublas" in message
                    or "cudnn" in message
                )
            )
            if not cuda_failure:
                raise

            # On small GPUs, keep the model in FP16 on CUDA and shrink only
            # the active text batch. Falling back the whole model to CPU after
            # one oversized batch throws away most of the available speed.
            try:
                torch.cuda.empty_cache()
            except Exception:
                pass
            if len(chunk) > 1:
                mid = max(1, len(chunk) // 2)
                return _translate_chunk(chunk[:mid]) + _translate_chunk(chunk[mid:])

            # Even one subtitle did not fit: only now degrade the model to CPU.
            _fallback_model_to_cpu()
            tokenizer.src_lang = requested_source
            encoded_cpu = tokenizer(chunk, return_tensors="pt", padding=True, truncation=True)
            generated = _generate_once(model, encoded_cpu)
            return tokenizer.batch_decode(generated.detach().cpu(), skip_special_tokens=True)

    return _translate_chunk(list(texts))



_NLLB_MODEL_NAME = "facebook/nllb-200-distilled-600M"
_NLLB_LANGUAGE_CODES = {"es": "spa_Latn", "pt-BR": "por_Latn", "pt": "por_Latn", "en-US": "eng_Latn", "en": "eng_Latn", "zh-CN": "zho_Hans", "zh": "zho_Hans", "zh-Hans": "zho_Hans"}
_nllb_cache: dict[str, Any] = {}


def _load_nllb():
    if "model" in _nllb_cache:
        return _nllb_cache["model"], _nllb_cache["tokenizer"]
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(_NLLB_MODEL_NAME, local_files_only=True)
    model = AutoModelForSeq2SeqLM.from_pretrained(_NLLB_MODEL_NAME, local_files_only=True)
    _nllb_cache["model"] = model
    _nllb_cache["tokenizer"] = tokenizer
    return model, tokenizer


@_serialized_batch(_nllb_lock)
def translate_nllb_batch(texts: list[str], *, source_language: str, target_language: str) -> list[str]:
    model, tokenizer = _load_nllb()
    source_code = _NLLB_LANGUAGE_CODES.get(source_language, "eng_Latn")
    target_code = _NLLB_LANGUAGE_CODES.get(target_language, "eng_Latn")
    tokenizer.src_lang = source_code
    encoded = tokenizer(texts, return_tensors="pt", padding=True, truncation=True)
    generated = model.generate(**encoded, forced_bos_token_id=tokenizer.convert_tokens_to_ids(target_code))
    return tokenizer.batch_decode(generated, skip_special_tokens=True)


def translation_backend_status() -> dict[str, Any]:
    return {"argos": argos_status(), "m2m100": m2m100_status()}


def test_translation_backend(
    engine: str, *, source_language: str, target_language: str, online_translate: Optional[Any] = None
) -> dict[str, Any]:
    sample_text = "Hello, this is a test."
    try:
        if engine == "argos" or (engine == "auto" and argos_status(source_language, target_language).get("available")):
            result = translate_argos_batch([sample_text], source_language="en-US", target_language=target_language)
            return {"ok": True, "engine": "argos", "sample_output": result[0] if result else ""}
        if engine == "m2m100" or (engine == "auto" and m2m100_status().get("available")):
            result = translate_m2m100_batch([sample_text], source_language="en-US", target_language=target_language)
            return {"ok": True, "engine": "m2m100", "sample_output": result[0] if result else ""}
        if online_translate is not None:
            result = online_translate(sample_text)
            return {"ok": True, "engine": "online", "sample_output": result}
        return {"ok": False, "engine": engine, "error": "Nenhum motor local disponível e nenhuma IA online configurada."}
    except Exception as exc:
        return {"ok": False, "engine": engine, "error": str(exc)}
