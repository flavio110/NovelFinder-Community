"""Adapters for the already installed NovelFinder local providers.

Imports are lazy so opening the UI does not load ASR/TTS models.
"""
from pathlib import Path
from .models import Segment

def transcribe_local(audio: Path, *, work_dir: Path | None = None) -> list[Segment]:
    """Run the canonical local/guarded transcription service and normalize its output."""
    from novelfinder.services.transcription import transcribe_video
    from novelfinder.services.translation import parse_timed_transcript
    root = Path(work_dir or audio.parent); transcript = root / "transcript.txt"
    transcribe_video(media_path=audio, output_path=transcript, force=False)
    return [Segment(s.id, s.start, s.end, s.text) for s in parse_timed_transcript(transcript.read_text(encoding="utf-8"))]

def translate_local(segments: list[Segment], language: str, *, source_language: str = "zh-CN", engine: str = "m2m100") -> list[Segment]:
    from novelfinder.services import local_translation
    fn = local_translation.translate_argos_batch if engine == "argos" else local_translation.translate_m2m100_batch
    texts = [s.text for s in segments]
    translated = fn(texts, source_language=source_language, target_language=language)
    if len(translated) != len(segments):
        raise RuntimeError("backend de tradução retornou quantidade diferente de segmentos")
    for segment, text in zip(segments, translated):
        value = str(text or "").strip()
        if not value: raise RuntimeError(f"tradução vazia no segmento {segment.id}")
        segment.translated_text, segment.status = value, "translated"
    return segments

def synthesize_chatterbox(segment: Segment, output: Path, *, voice: str = "default", language: str = "pt-BR", root: Path | None = None) -> Path:
    from novelfinder.services.chatterbox_voice import synthesize_chatterbox
    synthesize_chatterbox(text=segment.translated_text or segment.text, output_path=output, voice=voice, language=language, root=root)
    return output

def synthesize_edge(segment: Segment, output: Path, *, voice: str, language: str = "pt-BR", rate: str = "+0%") -> Path:
    """Real Edge TTS synthesis for one dubbing segment (network call to
    Microsoft's speech endpoint; fails honestly via BackendUnavailableError
    when edge-tts isn't installed or the endpoint is unreachable).

    Edge TTS returns MP3 bytes, but the pipeline's on-disk cache always uses a
    .wav suffix (pipeline.py:_cache_path) — transcode explicitly with ffmpeg
    rather than relying on content-sniffing to read an MP3 through a .wav name.
    """
    import subprocess
    import tempfile

    from novelfinder.dubbing.backends.edge_tts_backend import EdgeTTSBackend
    from novelfinder.dubbing.backends.models import TTSRequest
    from . import ffmpeg as _ffmpeg

    text = (segment.translated_text or segment.text).strip()
    percent = 0
    try:
        percent = int(round(float(str(rate).replace("%", "").replace("+", ""))))
    except ValueError:
        pass
    speed = max(0.5, 1.0 + percent / 100.0)
    request = TTSRequest(request_id=f"seg_{segment.id}", text=text, voice_id=voice, language=language, speed=speed)
    artifact = EdgeTTSBackend().synthesize(request)

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as handle:
        handle.write(artifact.audio_bytes)
        mp3_path = Path(handle.name)
    try:
        # The pipeline's staging path ends in .tmp, not .wav (pipeline.py's
        # `one()` appends a pid/thread suffix) — ffmpeg can't infer a
        # container from that extension, so name the format explicitly.
        _ffmpeg.run(["ffmpeg", "-y", "-i", str(mp3_path), "-ar", "48000", "-ac", "1", "-f", "wav", str(output)])
    finally:
        mp3_path.unlink(missing_ok=True)
    return output
