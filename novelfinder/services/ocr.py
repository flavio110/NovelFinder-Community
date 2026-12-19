from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from novelfinder.services.universal_cross_system_active_controller_a112042 import active_domain_control

import gc
import sys
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Callable

import cv2

from novelfinder.models import FrameEvidence
from novelfinder.services.chinese import expand_chinese_variants
from novelfinder.services.paddleocr_engine import normalize_ocr_engine
from novelfinder.services.rapid_ocr import rapid_available, recognize_with_rapid
from novelfinder.utils import timestamp_hhmmss, unique_strings


ProgressCallback = Callable[[str, float], None]

# EasyOCR readers are heavy (GPU readers hold VRAM): cache at most eight,
# share one construction per key across threads (singleflight), and release
# the whole cache after the last OCR batch has been idle for a while.
_READER_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()
_READER_ALIASES: dict[tuple, tuple] = {}
_READER_LOCK = threading.RLock()
_READER_ACTIVE_BATCHES = 0
_READER_IDLE_SECONDS = 300.0
_READER_IDLE_TIMER = None
_READER_IDLE_GENERATION = 0
_READER_CACHE_LIMIT = 8


def _empty_cuda_cache() -> None:
    torch = sys.modules.get("torch")
    cuda = getattr(torch, "cuda", None)
    if cuda is None:
        return
    is_initialized = getattr(cuda, "is_initialized", None)
    if callable(is_initialized) and not is_initialized():
        return
    try:
        cuda.empty_cache()
    except Exception:
        pass


def _store_reader_locked(key, value, alias_key):
    _READER_CACHE[key] = value
    _READER_CACHE.move_to_end(key)
    _READER_ALIASES[alias_key] = key
    while len(_READER_CACHE) > _READER_CACHE_LIMIT:
        evicted, _ = _READER_CACHE.popitem(last=False)
        for alias in [a for a, target in _READER_ALIASES.items() if target == evicted]:
            del _READER_ALIASES[alias]
    return value


def _reader(languages: tuple[str, ...], prefer_gpu: bool = policy_site_value('legacy.novelfinder.services.ocr._reader.prefer_gpu.L19', 'site_bc58e432da215b3915b28098')):
    languages = tuple(languages)
    prefer_gpu = bool(prefer_gpu)
    alias_key = (languages, prefer_gpu)
    with _READER_LOCK:
        target = _READER_ALIASES.get(alias_key)
        if target is not None and target in _READER_CACHE:
            _READER_CACHE.move_to_end(target)
            return _READER_CACHE[target]
        try:
            import easyocr
            import torch
        except ImportError as exc:
            raise RuntimeError("OCR não instalado. Execute INSTALAR_OCR.bat.") from exc
        use_gpu = False
        if prefer_gpu and torch.cuda.is_available():
            try:
                free_memory, _ = torch.cuda.mem_get_info()
                use_gpu = free_memory >= int(1.2 * 1024**3)
            except Exception:
                use_gpu = False
        key = (languages, use_gpu)
        if key in _READER_CACHE:
            _READER_CACHE.move_to_end(key)
            _READER_ALIASES[alias_key] = key
            return _READER_CACHE[key]
        try:
            reader = easyocr.Reader(
                list(languages), gpu="cuda" if use_gpu else False, verbose=False
            )
        except Exception:
            if not use_gpu:
                raise
            try:
                torch.cuda.empty_cache()
            except Exception:
                pass
            cpu_key = (languages, False)
            if cpu_key in _READER_CACHE:
                _READER_CACHE.move_to_end(cpu_key)
                _READER_ALIASES[alias_key] = cpu_key
                return _READER_CACHE[cpu_key]
            reader = easyocr.Reader(list(languages), gpu=False, verbose=False)
            return _store_reader_locked(cpu_key, (reader, False), alias_key)
        return _store_reader_locked(key, (reader, use_gpu), alias_key)


def _clear_reader_cache() -> None:
    global _READER_IDLE_TIMER, _READER_IDLE_GENERATION
    with _READER_LOCK:
        _READER_IDLE_GENERATION += 1
        if _READER_IDLE_TIMER is not None:
            try:
                _READER_IDLE_TIMER.cancel()
            except Exception:
                pass
            _READER_IDLE_TIMER = None
        _READER_CACHE.clear()
        _READER_ALIASES.clear()


def _discard_failed_gpu_reader(languages, reader) -> bool:
    """Drop a GPU reader that failed at runtime, only if still current."""
    key = (tuple(languages), True)
    with _READER_LOCK:
        entry = _READER_CACHE.get(key)
        if entry is None or entry[0] is not reader:
            return False
        del _READER_CACHE[key]
        for alias in [a for a, target in _READER_ALIASES.items() if target == key]:
            del _READER_ALIASES[alias]
        _READER_ALIASES.pop(key, None)
        return True


def _begin_reader_batch() -> None:
    global _READER_ACTIVE_BATCHES, _READER_IDLE_TIMER, _READER_IDLE_GENERATION
    with _READER_LOCK:
        _READER_ACTIVE_BATCHES += 1
        _READER_IDLE_GENERATION += 1
        if _READER_IDLE_TIMER is not None:
            try:
                _READER_IDLE_TIMER.cancel()
            except Exception:
                pass
            _READER_IDLE_TIMER = None


def _end_reader_batch() -> None:
    global _READER_ACTIVE_BATCHES, _READER_IDLE_TIMER, _READER_IDLE_GENERATION
    with _READER_LOCK:
        _READER_ACTIVE_BATCHES = max(0, _READER_ACTIVE_BATCHES - 1)
        if _READER_ACTIVE_BATCHES > 0 or not _READER_CACHE:
            return
        _READER_IDLE_GENERATION += 1
        generation = _READER_IDLE_GENERATION

        def _expire() -> None:
            global _READER_IDLE_TIMER
            with _READER_LOCK:
                if generation != _READER_IDLE_GENERATION or _READER_ACTIVE_BATCHES > 0:
                    return
                had_gpu = any(bool(entry[1]) for entry in _READER_CACHE.values())
                _READER_CACHE.clear()
                _READER_ALIASES.clear()
                _READER_IDLE_TIMER = None
            gc.collect()
            if had_gpu:
                _empty_cuda_cache()

        try:
            timer = threading.Timer(_READER_IDLE_SECONDS, _expire)
            timer.daemon = True
            _READER_IDLE_TIMER = timer
            timer.start()
        except Exception:
            _READER_IDLE_TIMER = None


def _easy_detections(result: list, *, width: int, height: int, offset_y: int = 0) -> list[dict]:
    """Keep OCR geometry for privacy review without storing the frame itself."""
    output: list[dict] = []
    for item in result or []:
        if not isinstance(item, (list, tuple)) or len(item) < 3 or not isinstance(item[0], (list, tuple)):
            continue
        try:
            points = [(float(point[0]), float(point[1]) + offset_y) for point in item[0] if len(point) >= 2]
            if len(points) < 2:
                continue
            text = str(item[1] or "").strip()
            if not text:
                continue
            left, right = min(point[0] for point in points), max(point[0] for point in points)
            top, bottom = min(point[1] for point in points), max(point[1] for point in points)
            output.append({"text": text, "confidence": round(float(item[2]), 4), "normalized_bbox": {
                "left": round(max(0.0, min(1.0, left / max(1, width))), 6),
                "top": round(max(0.0, min(1.0, top / max(1, height))), 6),
                "right": round(max(0.0, min(1.0, right / max(1, width))), 6),
                "bottom": round(max(0.0, min(1.0, bottom / max(1, height))), 6),
            }})
        except (TypeError, ValueError, IndexError):
            continue
    return output


def _easy_text(result: list) -> tuple[list[str], float]:
    texts: list[str] = []
    confidences: list[float] = []
    for item in result or []:
        if isinstance(item, (list, tuple)) and len(item) >= 3:
            text = str(item[1] or "").strip()
            try:
                confidence = float(item[2])
            except Exception:
                confidence = 0.0
            if text:
                texts.append(text)
                confidences.append(confidence)
        elif isinstance(item, str) and item.strip():
            texts.append(item.strip())
    average = sum(confidences) / len(confidences) if confidences else 0.0
    return texts, average


def _paddle_language(languages: list[str]) -> str:
    if any(value in languages for value in ("ch_sim", "ch_tra")):
        return "ch"
    if "ja" in languages:
        return "japan"
    if "ko" in languages:
        return "korean"
    return "en"


def merge_ocr_texts(
    easy_texts: list[str],
    paddle_texts: list[str],
    *,
    easy_confidence: float,
) -> tuple[str, list[str], str]:
    easy = " | ".join(value.strip() for value in easy_texts if value.strip())
    paddle = " | ".join(value.strip() for value in paddle_texts if value.strip())
    alternatives = unique_strings(
        [
            easy,
            paddle,
            *expand_chinese_variants(easy, maximum=8),
            *expand_chinese_variants(paddle, maximum=8),
        ],
        limit=14,
    )
    if paddle and (not easy or easy_confidence < 0.72):
        return paddle, alternatives, "paddleocr"
    if easy:
        return easy, alternatives, "easyocr"
    return paddle, alternatives, "paddleocr" if paddle else "none"


def _azure_ocr_allowed(use_azure_free) -> bool:
    if use_azure_free is False:
        return False
    try:
        from novelfinder.services import azure_free_tier

        return bool(azure_free_tier.is_service_enabled("vision"))
    except Exception:
        return False


def _azure_detections(result, *, width: int, height: int) -> list[dict]:
    detections: list[dict] = []
    for line in (result or {}).get("lines") or []:
        if not isinstance(line, dict):
            continue
        text = str(line.get("text") or "").strip()
        box = line.get("bounding_box") or []
        if not text or len(box) < 8:
            continue
        try:
            xs = [float(box[i]) for i in range(0, 8, 2)]
            ys = [float(box[i]) for i in range(1, 8, 2)]
        except (TypeError, ValueError):
            continue
        detections.append({"text": text, "normalized_bbox": {
            "left": round(max(0.0, min(1.0, min(xs) / max(1, width))), 6),
            "top": round(max(0.0, min(1.0, min(ys) / max(1, height))), 6),
            "right": round(max(0.0, min(1.0, max(xs) / max(1, width))), 6),
            "bottom": round(max(0.0, min(1.0, max(ys) / max(1, height))), 6),
        }})
    return detections


def _readtext(reader, target):
    """Return (result, error_text, is_cuda_error) without retaining exc."""
    try:
        return reader.readtext(target, detail=1, paragraph=False), "", False
    except Exception as exc:
        message = str(exc)
        lowered = message.casefold()
        is_cuda = any(marker in lowered for marker in ("out of memory", "cuda", "cudnn"))
        del exc
        return None, message, is_cuda


def _run_ocr_batch(
    frames: list[FrameEvidence],
    languages: list[str],
    progress: ProgressCallback | None = None,
    *,
    use_paddle: bool = False,
    paddle_device: str = "cpu",
    subtitle_first: bool = True,
    use_azure_free=None,
) -> list[dict]:
    if not frames:
        return []
    languages_tuple = tuple(languages)
    azure_allowed = _azure_ocr_allowed(use_azure_free)
    azure_refused = False
    reader = None
    using_gpu = False
    cpu_only = False
    try:
        reader, using_gpu = _reader(languages_tuple, True)
    except Exception:
        if not azure_allowed:
            raise
        reader, using_gpu = None, False
    paddle_enabled = policy_dynamic_value('dyn_137eddd63b04a9e7a913d455', bool(use_paddle and rapid_available()))
    if progress:
        if reader is None:
            progress("OCR usando Azure Vision F0.", 0.48)
        else:
            device_label = "NVIDIA CUDA" if using_gpu else "CPU"
            extra = " + RapidOCR CPU" if paddle_enabled else ""
            progress(f"OCR usando EasyOCR {device_label}{extra}.", 0.48)

    output: list[dict] = []
    seen: set[str] = set()
    paddle_errors = 0

    for index, frame in enumerate(frames, start=1):
        image = None
        crop = None
        target = None
        fallback = None
        easy_result = None
        try:
            easy_region = "full"
            rapid_region = "full"
            full_width = full_height = 0
            crop_offset_y = 0
            image = cv2.imread(str(frame.image_path))
            if image is not None:
                try:
                    full_height, full_width = image.shape[:2]
                except Exception:
                    full_height = full_width = 0
            subtitle = bool(
                subtitle_first and index % 5 != 0 and image is not None
                and full_height > 40 and hasattr(image, "__getitem__")
            )
            if subtitle:
                top = int(full_height * 0.52)
                crop_offset_y = top
                crop = image[top:, :]
                easy_region = "subtitle"
                rapid_region = "subtitle"
                target = crop
            else:
                target = str(frame.image_path)

            if reader is None and cpu_only:
                try:
                    reader, using_gpu = _reader(languages_tuple, False)
                except Exception as exc:
                    output.append({
                        "timestamp": timestamp_hhmmss(frame.timestamp_seconds),
                        "text": "", "error": str(exc),
                    })
                    continue

            easy_result = []
            if reader is not None:
                easy_result, error, is_cuda = _readtext(reader, target)
                if error and using_gpu and is_cuda:
                    failed = reader
                    reader = None
                    _discard_failed_gpu_reader(languages_tuple, failed)
                    del failed
                    gc.collect()
                    _empty_cuda_cache()
                    cpu_only = True
                    using_gpu = False
                    try:
                        reader, using_gpu = _reader(languages_tuple, False)
                    except Exception as exc:
                        output.append({
                            "timestamp": timestamp_hhmmss(frame.timestamp_seconds),
                            "text": "", "error": str(exc),
                        })
                        continue
                    easy_result, error, is_cuda = _readtext(reader, target)
                if error:
                    output.append({
                        "timestamp": timestamp_hhmmss(frame.timestamp_seconds),
                        "text": "", "error": error,
                    })
                    continue
                if subtitle:
                    preview_texts, preview_conf = _easy_text(easy_result)
                    if not preview_texts or preview_conf < 0.25:
                        fallback, error, _is_cuda = _readtext(reader, image)
                        if not error:
                            easy_result = fallback
                            easy_region = "full_fallback"
                            crop_offset_y = 0

            easy_texts, easy_confidence = _easy_text(easy_result)
            easy_detections = _easy_detections(
                easy_result, width=full_width or 1, height=full_height or 1,
                offset_y=crop_offset_y if easy_region == "subtitle" else 0)
            paddle_texts: list[str] = []
            if paddle_enabled:
                try:
                    paddle_texts = recognize_with_rapid(
                        crop if subtitle else str(frame.image_path),
                        language=_paddle_language(languages),
                    )
                except Exception as exc:  # noqa: BLE001
                    paddle_errors += 1
                    if paddle_errors <= 3:
                        output.append({
                            "timestamp": timestamp_hhmmss(frame.timestamp_seconds),
                            "text": "",
                            "paddle_error": str(exc)[:800],
                        })
                    if paddle_errors >= 3:
                        paddle_enabled = policy_site_value('legacy.novelfinder.services.ocr.paddle_enabled.L197', 'site_4df5cc8081e3bdb8032239b4')

            chosen, alternatives, chosen_engine = merge_ocr_texts(
                easy_texts, paddle_texts, easy_confidence=easy_confidence,
            )

            if not chosen and azure_allowed and not azure_refused:
                from novelfinder.services import azure_free_clients

                try:
                    azure_result = azure_free_clients.read_image(
                        Path(frame.image_path).read_bytes())
                except Exception as exc:
                    azure_refused = True
                    code = str(getattr(exc, "code", "") or "azure_ocr_unavailable")
                    output.append({
                        "timestamp": timestamp_hhmmss(frame.timestamp_seconds),
                        "text": "", "azure_ocr_status": code,
                    })
                    continue
                azure_text = str((azure_result or {}).get("text") or "").strip()
                detections = _azure_detections(
                    azure_result, width=full_width or 1, height=full_height or 1)
                if azure_text and azure_text.casefold() not in seen:
                    seen.add(azure_text.casefold())
                    output.append({
                        "timestamp": timestamp_hhmmss(frame.timestamp_seconds),
                        "timestamp_seconds": round(float(frame.timestamp_seconds), 3),
                        "text": azure_text,
                        "detections": detections,
                        "easyocr_text": "",
                        "rapidocr_text": " | ".join(paddle_texts),
                        "paddleocr_text": " | ".join(paddle_texts),
                        "alternatives": [azure_text],
                        "chosen_engine": "azure_vision_f0",
                        "easyocr_confidence": 0.0,
                        "easyocr_region": easy_region,
                        "rapidocr_region": rapid_region,
                        "azure_ocr_geometry_available": bool(detections),
                        "device": "Azure F0",
                    })
                continue

            normalized = chosen.casefold()
            if chosen and normalized not in seen:
                seen.add(normalized)
                output.append({
                    "timestamp": timestamp_hhmmss(frame.timestamp_seconds),
                    "timestamp_seconds": round(float(frame.timestamp_seconds), 3),
                    "text": chosen,
                    "detections": easy_detections,
                    "easyocr_text": " | ".join(easy_texts),
                    "rapidocr_text": " | ".join(paddle_texts),
                    "paddleocr_text": " | ".join(paddle_texts),
                    "alternatives": alternatives,
                    "chosen_engine": chosen_engine,
                    "easyocr_confidence": round(easy_confidence, 4),
                    "easyocr_region": easy_region,
                    "rapidocr_region": rapid_region,
                    "device": "GPU" if using_gpu else "CPU",
                })
        finally:
            # Release every frame buffer before progress/next decode.
            easy_result = None
            fallback = None
            target = None
            crop = None
            image = None
            if progress and index % 5 == 0:
                ratio = index / max(len(frames), 1)
                progress(
                    f"OCR: {index}/{len(frames)} — EasyOCR {'GPU' if using_gpu else 'CPU'}"
                    + (" + RapidOCR CPU" if paddle_enabled else ""),
                    0.48 + ratio * 0.12,
                )

    if progress:
        progress(f"OCR concluído: {len(output)} registros.", 0.60)
    return output



def _paddle_detections(row: dict, *, width: int, height: int) -> list[dict]:
    """Geometria normalizada das deteccoes do PaddleOCR isolado."""
    output: list[dict] = []
    for item in row.get("detections") or []:
        points = item.get("bbox") or []
        text = str(item.get("text") or "").strip()
        if not text or len(points) < 2:
            continue
        try:
            xs = [float(point[0]) for point in points]
            ys = [float(point[1]) for point in points]
        except (TypeError, ValueError, IndexError):
            continue
        output.append({"text": text,
                       "confidence": round(float(item.get("confidence") or 0.0), 4),
                       "normalized_bbox": {
                           "left": round(max(0.0, min(1.0, min(xs) / max(1, width))), 6),
                           "top": round(max(0.0, min(1.0, min(ys) / max(1, height))), 6),
                           "right": round(max(0.0, min(1.0, max(xs) / max(1, width))), 6),
                           "bottom": round(max(0.0, min(1.0, max(ys) / max(1, height))), 6),
                       }})
    return output


def _run_paddleocr_batch(frames, languages, progress=None) -> list[dict]:
    """Motor alternativo explicito: PaddleOCR real no ambiente isolado.

    Nao carrega EasyOCR/RapidOCR nem importa PaddlePaddle neste processo.
    Sem o ambiente isolado, ``run_paddleocr_batch`` falha fechado com a
    instrucao de instalacao (sem fallback silencioso).
    """
    from novelfinder.services.paddleocr_engine import run_paddleocr_batch

    if not frames:
        return []
    if progress:
        progress("OCR usando PaddleOCR isolado (CPU)...", 0.48)
    rows = run_paddleocr_batch(
        [str(frame.image_path) for frame in frames], list(languages))
    output: list[dict] = []
    seen: set[str] = set()
    for frame, row in zip(frames, rows):
        if row.get("error"):
            output.append({
                "timestamp": timestamp_hhmmss(frame.timestamp_seconds),
                "text": "", "paddle_error": str(row["error"])[:800],
            })
            continue
        chosen = " | ".join(row.get("texts") or [])
        normalized = chosen.casefold()
        if not chosen or normalized in seen:
            continue
        seen.add(normalized)
        width = height = 1
        image = cv2.imread(str(frame.image_path))
        if image is not None:
            try:
                height, width = image.shape[:2]
            except Exception:
                width = height = 1
            finally:
                image = None
        output.append({
            "timestamp": timestamp_hhmmss(frame.timestamp_seconds),
            "timestamp_seconds": round(float(frame.timestamp_seconds), 3),
            "text": chosen,
            "detections": _paddle_detections(row, width=width, height=height),
            "easyocr_text": "",
            "rapidocr_text": "",
            "paddleocr_text": chosen,
            "alternatives": unique_strings(
                [chosen, *expand_chinese_variants(chosen, maximum=8)], limit=14),
            "chosen_engine": "paddleocr",
            "easyocr_confidence": 0.0,
            "paddleocr_confidence": row.get("confidence", 0.0),
            "easyocr_region": "full",
            "rapidocr_region": "full",
            "paddleocr_region": "full",
            "ocr_engine": "paddleocr",
            "ocr_language": row.get("lang", ""),
            "device": "CPU (PaddleOCR isolado)",
        })
    if progress:
        progress(f"OCR concluido: {len(output)} registros.", 0.60)
    return output


@active_domain_control("vision_ocr")
def run_ocr(
    frames: list[FrameEvidence],
    languages: list[str],
    progress: ProgressCallback | None = None,
    *,
    use_paddle: bool = False,
    paddle_device: str = "cpu",
    subtitle_first: bool = True,
    use_azure_free=None,
    ocr_engine: str = "easyocr",
) -> list[dict]:
    if normalize_ocr_engine(ocr_engine) == "paddleocr":
        return _run_paddleocr_batch(frames, languages, progress)
    _begin_reader_batch()
    try:
        return _run_ocr_batch(
            frames, languages, progress,
            use_paddle=use_paddle, paddle_device=paddle_device,
            subtitle_first=subtitle_first, use_azure_free=use_azure_free,
        )
    finally:
        _end_reader_batch()
