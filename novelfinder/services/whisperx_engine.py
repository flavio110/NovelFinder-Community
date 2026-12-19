"""Motor ASR alternativo WhisperX (seleção explícita, ambiente isolado).

O WhisperX nunca é o padrão do NovelFinder e nunca é importado no ambiente
principal: ele fixa ``torch~=2.8.0`` e ``huggingface-hub<1``, que conflitam
com o ambiente principal. Por isso roda como subprocesso no Python isolado
``.venv_whisperx`` (ver ``tools/setup_whisperx_env.py`` e ``docs/WHISPERX.md``),
executando ``whisperx_worker.py`` ao lado deste módulo.

Seleção explícita, nesta ordem:
1. argumento ``engine="whisperx"`` em ``transcribe_video`` /
   ``PipelineOptions.asr_engine="whisperx"``;
2. variável de ambiente ``NOVELFINDER_ASR_ENGINE=whisperx``.

Sem seleção, o motor continua sendo o faster-whisper local (com os caminhos
existentes de legenda em cache e ASR remoto). Se o WhisperX for selecionado
mas o ambiente isolado não existir, a transcrição falha de forma explícita —
sem fallback silencioso para outro motor, para o usuário saber o que rodou.

Saídas (mesma arquitetura do motor nativo, para o gate de qualidade e o
restante do pipeline consumirem sem mudança):
- ``transcript.txt`` (ou o ``output_path`` pedido): linhas ``[HH:MM:SS.mmm] texto``;
- ``<stem>.segments.json``: segmentos com ``words`` palavra-a-palavra
  (``start``/``end``/``word``/``probability`` e ``speaker`` quando houver);
- ``transcription_quality.json`` (ou ``<stem>.quality.json``): ``source="whisperx"``;
- ``<stem>.words.srt`` e ``<stem>.words.vtt``: uma cue por palavra, com os
  timestamps do alinhamento forçado wav2vec2 do WhisperX.

Diarização é opcional e desligada por padrão. Só quando ``diarize=True`` é
exigido um token Hugging Face (``NOVELFINDER_WHISPERX_HF_TOKEN`` ou
``HF_TOKEN``), porque o modelo pyannote de diarização é gated. O token é
passado ao subprocesso só por variável de ambiente, nunca por argv nem log.
Transcrição + alinhamento não exigem token nem cadastro.
"""

from __future__ import annotations

import difflib
import html
import json
import os
import re
import statistics
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

ProgressCallback = Callable[[str, float], None]
Runner = Callable[..., Any]

ENGINE_FASTER_WHISPER = "faster_whisper"
ENGINE_WHISPERX = "whisperx"
_ENV_ENGINE = "NOVELFINDER_ASR_ENGINE"
_ENV_PYTHON = "NOVELFINDER_WHISPERX_PYTHON"
_TOKEN_ENV_NAMES = ("NOVELFINDER_WHISPERX_HF_TOKEN", "HF_TOKEN")
_ALIASES = {
    "faster_whisper": ENGINE_FASTER_WHISPER,
    "faster-whisper": ENGINE_FASTER_WHISPER,
    "whisper": ENGINE_FASTER_WHISPER,
    "local": ENGINE_FASTER_WHISPER,
    "whisperx": ENGINE_WHISPERX,
    "whisper-x": ENGINE_WHISPERX,
    "whisper_x": ENGINE_WHISPERX,
}


def resolve_asr_engine(
    explicit: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Resolve o motor ASR. Padrão: faster-whisper; WhisperX só explícito."""
    env = os.environ if environ is None else environ
    raw = str(explicit or env.get(_ENV_ENGINE) or ENGINE_FASTER_WHISPER).strip().casefold()
    engine = _ALIASES.get(raw)
    if engine is None:
        raise ValueError(
            f"Motor ASR desconhecido: {raw!r}. Use 'faster_whisper' (padrão) "
            "ou 'whisperx' (alternativo, seleção explícita)."
        )
    return engine


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def default_whisperx_python(
    root: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Python do ambiente isolado (``.venv_whisperx``), ou override por env."""
    env = os.environ if environ is None else environ
    override = str(env.get(_ENV_PYTHON) or "").strip()
    if override:
        return Path(override)
    base = Path(root) if root is not None else project_root()
    if os.name == "nt":
        return base / ".venv_whisperx" / "Scripts" / "python.exe"
    return base / ".venv_whisperx" / "bin" / "python"


def worker_path() -> Path:
    return Path(__file__).resolve().with_name("whisperx_worker.py")


def probe_whisperx(
    python_path: Path | None = None,
    *,
    runner: Runner | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Verifica o ambiente isolado sem carregar modelo algum."""
    python = Path(python_path) if python_path is not None else default_whisperx_python(environ=environ)
    if not python.is_file():
        return {
            "available": False,
            "python": str(python),
            "reason": "ambiente isolado .venv_whisperx não encontrado; "
            "rode tools/setup_whisperx_env.py",
        }
    run = runner or subprocess.run
    try:
        proc = run(
            [str(python), str(worker_path()), "--probe"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
    except Exception as exc:  # ambiente quebrado não pode derrubar o app
        return {"available": False, "python": str(python), "reason": f"{type(exc).__name__}: {exc}"}
    payload: dict[str, Any] = {}
    for line in reversed(str(getattr(proc, "stdout", "") or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
            except ValueError:
                payload = {}
            break
    available = getattr(proc, "returncode", 1) == 0 and bool(payload.get("available"))
    return {"python": str(python), **payload, "available": available}


# ---------------------------------------------------------------------------
# Normalização do resultado do WhisperX para o formato NovelFinder
# ---------------------------------------------------------------------------

def _float(value: Any, default: float | None = None) -> float | None:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_whisperx_segments(raw_segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Converte segmentos WhisperX para o sidecar nativo (``words`` incluído).

    Palavras sem timestamp do alinhamento (acontece com números/símbolos)
    recebem tempo estimado proporcional dentro do segmento e são marcadas
    com ``aligned=False`` — nunca inventamos precisão que não existe.
    """
    segments: list[dict[str, Any]] = []
    for raw in raw_segments or []:
        if not isinstance(raw, Mapping):
            continue
        text = re.sub(r"\s+", " ", str(raw.get("text") or "")).strip()
        if not text:
            continue
        start = max(0.0, _float(raw.get("start"), 0.0) or 0.0)
        end = max(start + 0.04, _float(raw.get("end"), start + 0.04) or start + 0.04)
        raw_words = [w for w in (raw.get("words") or []) if isinstance(w, Mapping)]
        words: list[dict[str, Any]] = []
        total = max(1, len(raw_words))
        for index, raw_word in enumerate(raw_words):
            word_text = str(raw_word.get("word") or "").strip()
            if not word_text:
                continue
            w_start = _float(raw_word.get("start"))
            w_end = _float(raw_word.get("end"))
            aligned = w_start is not None and w_end is not None
            if not aligned:
                span = end - start
                w_start = start + span * index / total
                w_end = start + span * (index + 1) / total
            w_start = min(max(start, float(w_start)), end)
            w_end = min(max(w_start + 0.01, float(w_end)), max(end, w_start + 0.01))
            score = _float(raw_word.get("score", raw_word.get("probability")))
            word: dict[str, Any] = {
                "start": round(w_start, 3),
                "end": round(w_end, 3),
                "word": word_text,
                "probability": round(score, 4) if score is not None else None,
                "aligned": aligned,
            }
            speaker = str(raw_word.get("speaker") or raw.get("speaker") or "").strip()
            if speaker:
                word["speaker"] = speaker
            words.append(word)
        # Tempos de palavra monotônicos (alinhamento pode regredir 1-2 ms).
        cursor = start
        for word in words:
            if word["start"] < cursor:
                word["start"] = round(cursor, 3)
            if word["end"] <= word["start"]:
                word["end"] = round(word["start"] + 0.01, 3)
            cursor = word["start"]
        scores = [w["probability"] for w in words if w["probability"] is not None]
        confidence = round(sum(scores) / len(scores), 4) if scores else None
        segment: dict[str, Any] = {
            "id": len(segments) + 1,
            "start": round(start, 3),
            "end": round(end, 3),
            "text": text,
            "avg_logprob": None,
            "no_speech_prob": None,
            "average_word_probability": confidence,
            "confidence": confidence,
            "confidence_is_alignment_score": True,
            "low_confidence": bool(confidence is not None and confidence < 0.35),
            "aligned": bool(words) and all(w["aligned"] for w in words),
            "words": words,
        }
        speaker = str(raw.get("speaker") or "").strip()
        if speaker:
            segment["speaker"] = speaker
        segments.append(segment)
    segments.sort(key=lambda item: (item["start"], item["end"]))
    for index, segment in enumerate(segments, start=1):
        segment["id"] = index
    return segments


def _subtitle_timestamp(seconds: float, *, comma: bool) -> str:
    milliseconds = max(0, int(round(float(seconds) * 1000)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    separator = "," if comma else "."
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def _word_cues(segments: Sequence[Mapping[str, Any]]) -> list[tuple[float, float, str]]:
    cues: list[tuple[float, float, str]] = []
    for segment in segments:
        words = segment.get("words") or []
        if not words:  # sem palavras, a cue é o próprio segmento
            text = str(segment.get("text") or "").strip()
            if text:
                cues.append((float(segment["start"]), float(segment["end"]), text))
            continue
        for word in words:
            text = str(word.get("word") or "").strip()
            if not text:
                continue
            speaker = str(word.get("speaker") or segment.get("speaker") or "").strip()
            if speaker:
                text = f"{speaker}: {text}"
            cues.append((float(word["start"]), float(word["end"]), text))
    return cues


def render_word_srt(segments: Sequence[Mapping[str, Any]]) -> str:
    """SRT palavra-a-palavra: uma cue por palavra alinhada."""
    blocks = [
        "\n".join(
            [
                str(index),
                f"{_subtitle_timestamp(start, comma=True)} --> {_subtitle_timestamp(end, comma=True)}",
                html.escape(text, quote=False),
            ]
        )
        for index, (start, end, text) in enumerate(_word_cues(segments), start=1)
    ]
    return "\n\n".join(blocks).strip() + "\n" if blocks else ""


def render_word_vtt(segments: Sequence[Mapping[str, Any]]) -> str:
    """WebVTT palavra-a-palavra: uma cue por palavra alinhada."""
    blocks = ["WEBVTT", ""]
    for start, end, text in _word_cues(segments):
        blocks.extend(
            [
                f"{_subtitle_timestamp(start, comma=False)} --> {_subtitle_timestamp(end, comma=False)}",
                html.escape(text, quote=False),
                "",
            ]
        )
    return "\n".join(blocks).rstrip() + "\n"


def _transcript_timestamp(seconds: float) -> str:
    return _subtitle_timestamp(seconds, comma=False)


def _atomic_write_text(path: Path, content: str) -> None:
    try:
        from novelfinder.services.safe_io import atomic_write_text

        atomic_write_text(path, content)
    except Exception:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    try:
        from novelfinder.services.safe_io import atomic_write_json

        atomic_write_json(path, dict(payload))
    except Exception:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_whisperx_outputs(
    result: Mapping[str, Any],
    output_path: Path,
    *,
    model_name: str = "small",
    diarize: bool = False,
) -> str:
    """Grava transcript/segments/quality + SRT/VTT palavra-a-palavra."""
    output_path = Path(output_path)
    segments = normalize_whisperx_segments(result.get("segments") or [])
    if not segments:
        raise RuntimeError("WhisperX não produziu segmentos de transcrição.")
    language = str(result.get("language") or "unknown")
    aligned = bool(result.get("aligned", True)) and all(s["aligned"] for s in segments if s["words"])
    speakers = sorted(
        {
            str(word.get("speaker") or segment.get("speaker") or "")
            for segment in segments
            for word in (segment.get("words") or [{}])
        }
        - {""}
    )
    confidences = [s["confidence"] for s in segments if s["confidence"] is not None]
    average_confidence = round(sum(confidences) / len(confidences), 4) if confidences else 0.0
    low_ids = [s["id"] for s in segments if s["low_confidence"]]
    low_ratio = len(low_ids) / max(1, len(segments))
    word_count = sum(len(s["words"]) for s in segments)
    gap_recovery = {"enabled": False, "window_count": 0, "recovered_count": 0, "status": "disabled"}
    diarization = {"enabled": bool(diarize), "speakers": speakers}

    lines = [f"# Idioma detectado: {language}", "# Fonte: whisperx", ""]
    lines.extend(
        f"[{_transcript_timestamp(float(s['start']))}] {s['text']}" for s in segments
    )
    transcript = "\n".join(lines).strip() + "\n"

    output_path.parent.mkdir(parents=True, exist_ok=True)
    word_srt_path = output_path.with_name(f"{output_path.stem}.words.srt")
    word_vtt_path = output_path.with_name(f"{output_path.stem}.words.vtt")
    _atomic_write_text(output_path, transcript)
    _atomic_write_text(word_srt_path, render_word_srt(segments))
    _atomic_write_text(word_vtt_path, render_word_vtt(segments))
    _atomic_write_json(
        output_path.with_suffix(".segments.json"),
        {
            "language": language,
            "source": ENGINE_WHISPERX,
            "engine": ENGINE_WHISPERX,
            "whisperx_version": result.get("whisperx_version"),
            "device": result.get("device"),
            "compute_type": result.get("compute_type"),
            "batched": True,
            "batch_size": result.get("batch_size"),
            "mode": ENGINE_WHISPERX,
            "model": model_name,
            "word_timestamps": True,
            "aligned": aligned,
            "diarization": diarization,
            "gap_recovery": gap_recovery,
            "average_confidence": average_confidence,
            "confidence_is_alignment_score": True,
            "low_confidence_ratio": round(low_ratio, 4),
            "low_confidence_segment_ids": low_ids,
            "word_count": word_count,
            "word_srt_path": str(word_srt_path),
            "word_vtt_path": str(word_vtt_path),
            "segments": segments,
        },
    )
    quality_path = (
        output_path.with_name("transcription_quality.json")
        if output_path.name == "transcript.txt"
        else output_path.with_suffix(".quality.json")
    )
    _atomic_write_json(
        quality_path,
        {
            "version": "whisperx-1",
            "state": "complete" if aligned and low_ratio <= 0.12 else "review_recommended",
            "successful": True,
            "source": ENGINE_WHISPERX,
            "engine": ENGINE_WHISPERX,
            "language": language,
            "whisper_used": True,
            "segment_count": len(segments),
            "word_count": word_count,
            "average_confidence": average_confidence,
            "low_confidence_ratio": round(low_ratio, 4),
            "low_confidence_segment_ids": low_ids,
            "device": result.get("device"),
            "model": model_name,
            "mode": ENGINE_WHISPERX,
            "aligned": aligned,
            "diarization": diarization,
            "gap_recovery": gap_recovery,
        },
    )
    return transcript


def _cached_whisperx_transcript(output_path: Path) -> str | None:
    """Reusa cache só se ele foi produzido pelo próprio WhisperX."""
    try:
        quality_path = (
            output_path.with_name("transcription_quality.json")
            if output_path.name == "transcript.txt"
            else output_path.with_suffix(".quality.json")
        )
        quality = json.loads(quality_path.read_text(encoding="utf-8-sig"))
        if str(quality.get("source") or "").casefold() != ENGINE_WHISPERX:
            return None
        if output_path.is_file() and output_path.stat().st_size > 20:
            return output_path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    return None


def transcribe_with_whisperx(
    media_path: Path,
    output_path: Path,
    model_name: str = "small",
    progress: ProgressCallback | None = None,
    *,
    language: str | None = None,
    device: str = "auto",
    compute_type: str | None = None,
    batch_size: int | None = None,
    vad_method: str = "pyannote",
    diarize: bool = False,
    min_speakers: int | None = None,
    max_speakers: int | None = None,
    force: bool = False,
    python_path: Path | None = None,
    runner: Runner | None = None,
    timeout_seconds: float | None = None,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Transcreve + alinha palavra-a-palavra no ambiente isolado.

    Falha explicitamente (sem fallback) se o ambiente isolado não existir ou
    se a diarização for pedida sem token. Token nunca vai em argv/log.
    """
    media_path = Path(media_path)
    output_path = Path(output_path)
    env_source = os.environ if environ is None else environ
    if not media_path.is_file():
        raise FileNotFoundError(f"Mídia não encontrada para o WhisperX: {media_path}")
    if not force:
        cached = _cached_whisperx_transcript(output_path)
        if cached:
            if progress:
                progress("Usando transcrição WhisperX já existente.", 0.35)
            return cached
    token = ""
    if diarize:
        for name in _TOKEN_ENV_NAMES:
            token = str(env_source.get(name) or "").strip()
            if token:
                break
        if not token:
            raise ValueError(
                "Diarização WhisperX é opcional e exige token Hugging Face "
                "(modelo pyannote gated): defina NOVELFINDER_WHISPERX_HF_TOKEN "
                "ou HF_TOKEN, ou rode sem diarização (padrão, sem token)."
            )
    python = (
        Path(python_path)
        if python_path is not None
        else default_whisperx_python(environ=env_source)
    )
    if not python.is_file():
        raise RuntimeError(
            "WhisperX selecionado explicitamente, mas o ambiente isolado não "
            f"existe ({python}). Rode: python tools/setup_whisperx_env.py "
            "(ou volte ao motor padrão faster-whisper)."
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        prefix="whisperx_result_", suffix=".json", dir=str(output_path.parent), delete=False
    )
    result_path = Path(handle.name)
    handle.close()
    command = [
        str(python),
        str(worker_path()),
        "--input",
        str(media_path),
        "--output-json",
        str(result_path),
        "--model",
        str(model_name or "small"),
        "--device",
        str(device or "auto"),
        "--vad-method",
        str(vad_method or "pyannote"),
    ]
    if compute_type:
        command += ["--compute-type", str(compute_type)]
    if language:
        command += ["--language", str(language)]
    if batch_size:
        command += ["--batch-size", str(int(batch_size))]
    if diarize:
        command.append("--diarize")
        if min_speakers:
            command += ["--min-speakers", str(int(min_speakers))]
        if max_speakers:
            command += ["--max-speakers", str(int(max_speakers))]
    child_env = dict(env_source)
    child_env["PYTHONIOENCODING"] = "utf-8"
    if diarize and token:
        child_env["HF_TOKEN"] = token
    if progress:
        progress(f"Transcrevendo com WhisperX isolado ({model_name})...", 0.25)
    run = runner or subprocess.run
    try:
        proc = run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=child_env,
            timeout=timeout_seconds,
        )
        if getattr(proc, "returncode", 1) != 0:
            detail = "\n".join(
                part
                for part in (
                    str(getattr(proc, "stderr", "") or "").strip(),
                    str(getattr(proc, "stdout", "") or "").strip(),
                )
                if part
            )
            if token:
                detail = detail.replace(token, "<redacted>")
            raise RuntimeError(f"WhisperX falhou (código {proc.returncode}): {detail[-2000:]}")
        result = json.loads(result_path.read_text(encoding="utf-8"))
    finally:
        result_path.unlink(missing_ok=True)
    transcript = write_whisperx_outputs(
        result, output_path, model_name=str(model_name or "small"), diarize=diarize
    )
    if progress:
        progress("Transcrição WhisperX concluída (palavra-a-palavra).", 0.70)
    return transcript


# ---------------------------------------------------------------------------
# Harness de validação de alinhamento (referência conhecida x candidato)
# ---------------------------------------------------------------------------

def _normalize_word(word: str) -> str:
    folded = unicodedata.normalize("NFKD", str(word or "").casefold())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", folded)


def _flatten_words(segments: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for segment in segments or []:
        for word in segment.get("words") or []:
            key = _normalize_word(str(word.get("word") or ""))
            if not key:
                continue
            words.append(
                {
                    "key": key,
                    "word": str(word.get("word") or "").strip(),
                    "start": _float(word.get("start")),
                    "end": _float(word.get("end")),
                }
            )
    return words


def compare_word_alignment(
    reference_segments: Sequence[Mapping[str, Any]],
    candidate_segments: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Compara tempos de palavra do candidato contra uma referência conhecida.

    Casa palavras normalizadas (sem acento/pontuação) por sequência e mede o
    desvio absoluto de início/fim das palavras casadas. Usado para validar o
    alinhamento PT num trecho com transcrição já pronta.
    """
    reference = _flatten_words(reference_segments)
    candidate = _flatten_words(candidate_segments)
    matcher = difflib.SequenceMatcher(
        a=[w["key"] for w in reference], b=[w["key"] for w in candidate], autojunk=False
    )
    start_deltas: list[float] = []
    end_deltas: list[float] = []
    matched = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            continue
        for offset in range(i2 - i1):
            ref = reference[i1 + offset]
            cand = candidate[j1 + offset]
            matched += 1
            if ref["start"] is not None and cand["start"] is not None:
                start_deltas.append(abs(cand["start"] - ref["start"]))
            if ref["end"] is not None and cand["end"] is not None:
                end_deltas.append(abs(cand["end"] - ref["end"]))
    timed = [w for w in candidate if w["start"] is not None and w["end"] is not None]
    monotonic = all(
        timed[i]["start"] <= timed[i + 1]["start"] + 1e-9 for i in range(len(timed) - 1)
    )

    def _stats(values: list[float]) -> dict[str, float | None]:
        if not values:
            return {"mean": None, "median": None, "max": None}
        return {
            "mean": round(statistics.fmean(values), 4),
            "median": round(statistics.median(values), 4),
            "max": round(max(values), 4),
        }

    return {
        "reference_word_count": len(reference),
        "candidate_word_count": len(candidate),
        "matched_word_count": matched,
        "match_ratio": round(matched / max(1, len(reference)), 4),
        "candidate_timed_ratio": round(len(timed) / max(1, len(candidate)), 4),
        "candidate_monotonic": monotonic,
        "start_delta_seconds": _stats(start_deltas),
        "end_delta_seconds": _stats(end_deltas),
    }
