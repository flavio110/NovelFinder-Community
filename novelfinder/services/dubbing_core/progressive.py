"""Prepare normalized clip files while later TTS jobs are still running."""
from pathlib import Path
import wave


class ProgressiveMixer:
    def __init__(self, segments, directory: Path, sample_rate: int, chunk_seconds: float):
        self.segments = segments
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.rate = sample_rate
        self.next_index = 0
        self.ready = set()
        self.paths = []
        self.prepared = {}

    def completed(self, index):
        from .pipeline import _read_mono_pcm16

        self.ready.add(index)
        while self.next_index in self.ready:
            segment_index = self.next_index
            segment = self.segments[segment_index]
            samples = _read_mono_pcm16(Path(segment.audio_path), self.rate)
            prepared_path = self.directory / f"segment-{segment_index:06d}.wav"
            with wave.open(str(prepared_path), "wb") as sink:
                sink.setnchannels(1)
                sink.setsampwidth(2)
                sink.setframerate(self.rate)
                sink.writeframes(samples.astype("<i2", copy=False).tobytes())
            self.paths.append(prepared_path)
            self.prepared[segment_index] = prepared_path
            self.next_index += 1

    def finish(self, output: Path, placements=None):
        if self.next_index != len(self.segments):
            raise RuntimeError("PROGRESSIVE_TIMELINE_INCOMPLETE")

        from dataclasses import replace
        from .pipeline import DubbingPipeline

        prepared_segments = [
            replace(segment, audio_path=str(self.prepared[index]))
            for index, segment in enumerate(self.segments)
        ]
        # Same segment ids, so the timing gate's planned positions still apply.
        stats = DubbingPipeline._mix(prepared_segments, Path(output), self.rate, placements=placements)
        stats.update(progressive=True, prepared_blocks=len(self.paths))
        return stats
