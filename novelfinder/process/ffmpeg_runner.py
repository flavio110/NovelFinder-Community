"""
novelfinder.process.ffmpeg_runner — FFmpeg-specific process wrapper.

Builds on ProcessRunner with:
  - Hardcoded executable resolution (ffmpeg / ffprobe from PATH or explicit path)
  - -y flag added automatically (overwrite output without prompt)
  - -loglevel error by default to keep stderr clean
  - Input path validation before shell submission
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import List, Optional

from novelfinder.process.process_runner import ProcessResult, ProcessRunner


class FFmpegPathError(Exception):
    """ffmpeg or ffprobe executable not found."""


class FFmpegRunner:
    """
    Thin wrapper around ProcessRunner for FFmpeg/FFprobe commands.

    If ``ffmpeg_path`` or ``ffprobe_path`` are not given, the runner resolves
    them from PATH via ``shutil.which``.

    Path validation rejects only null bytes. Commands always run as an
    argument list with shell=False, so shell metacharacters in a file name
    (``!``, ``&``, ``;`` ...) are inert and legitimate titles must pass.
    """

    def __init__(
        self,
        *,
        ffmpeg_path: Optional[str] = None,
        ffprobe_path: Optional[str] = None,
        default_timeout_s: float = 3600.0,
        extra_loglevel: str = "error",
    ) -> None:
        self._ffmpeg = ffmpeg_path or shutil.which("ffmpeg") or "ffmpeg"
        self._ffprobe = ffprobe_path or shutil.which("ffprobe") or "ffprobe"
        self._runner = ProcessRunner(default_timeout_s=default_timeout_s)
        self._loglevel = extra_loglevel

    # ── path safety ───────────────────────────────────────────────────────────

    def validate_path(self, path: str, *, label: str = "path") -> None:
        """
        Reject paths that would be dangerous to pass to FFmpeg.

        Raises ValueError only for null bytes (the one character an argv
        element cannot carry). Commands run as an argument list with
        shell=False, so metacharacters in legitimate titles are inert.
        Does NOT require the path to exist (FFmpeg may create outputs).
        """
        if "\x00" in path:
            raise ValueError(f"{label} contains a null byte")

    # ── commands ──────────────────────────────────────────────────────────────

    def run(
        self,
        args: List[str],
        *,
        timeout_s: Optional[float] = None,
        check: bool = True,
    ) -> ProcessResult:
        """
        Run ffmpeg with ``args``.

        ``-y`` (overwrite) and ``-loglevel {self._loglevel}`` are prepended
        automatically.  Do not include the ``ffmpeg`` executable in ``args``.
        """
        command = [self._ffmpeg, "-y", "-loglevel", self._loglevel] + args
        return self._runner.run(command, timeout_s=timeout_s, check=check)

    def probe(self, input_path: str) -> dict:
        """
        Run ffprobe on ``input_path`` and return the parsed JSON.

        Raises ValueError on path validation failure.
        Raises ProcessError if ffprobe exits non-zero.
        """
        self.validate_path(input_path, label="input_path")
        result = self._runner.run(
            [
                self._ffprobe,
                "-v", "quiet",
                "-print_format", "json",
                "-show_format",
                "-show_streams",
                input_path,
            ],
            check=True,
        )
        return json.loads(result.stdout)
