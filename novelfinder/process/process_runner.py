"""
novelfinder.process.process_runner — safe external process execution.

Safety guarantees:
  - command must be list[str], never a bare string (prevents shell injection)
  - shell=False always (subprocess never spawns a shell)
  - Timeout enforced via Popen + communicate(timeout); kills the process on expiry
  - stdout and stderr are always captured (no leaking to parent TTY)
"""
from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass(frozen=True)
class ProcessResult:
    command: tuple           # immutable snapshot of the command list
    returncode: int
    stdout: str
    stderr: str
    elapsed_s: float
    timed_out: bool = False

    def succeeded(self) -> bool:
        return self.returncode == 0 and not self.timed_out


class ProcessError(Exception):
    """Raised when a process exits with a non-zero code and check=True."""

    def __init__(self, result: "ProcessResult") -> None:
        self.result = result
        super().__init__(
            f"Process exited with code {result.returncode}: {' '.join(result.command[:3])}"
        )


class ProcessTimeoutError(ProcessError):
    """Raised when a process exceeds its timeout and check=True."""

    def __init__(self, result: "ProcessResult") -> None:
        self.result = result
        Exception.__init__(
            self,
            f"Process timed out after {result.elapsed_s:.1f}s: {' '.join(result.command[:3])}",
        )



def _terminate_tree(proc: "subprocess.Popen[bytes]") -> None:
    """Kill the process and, when possible, its children holding the pipes."""
    try:
        import psutil

        parent = psutil.Process(proc.pid)
        children = parent.children(recursive=True)
        for child in children:
            try:
                child.kill()
            except Exception:
                pass
        parent.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass

class ProcessRunner:
    """
    Runs external processes with timeout, captured output, and no shell injection.

    Parameters
    ----------
    default_timeout_s:
        Default timeout for every run() call.  Can be overridden per call.
    cwd:
        Default working directory.  Can be overridden per call.
    extra_env:
        Extra environment variables merged into the subprocess environment.
    """

    def __init__(
        self,
        *,
        default_timeout_s: float = 60.0,
        cwd: Optional[str] = None,
        extra_env: Optional[Dict[str, str]] = None,
    ) -> None:
        self._default_timeout_s = default_timeout_s
        self._cwd = cwd
        self._extra_env = extra_env or {}

    def run(
        self,
        command: List[str],
        *,
        timeout_s: Optional[float] = None,
        cwd: Optional[str] = None,
        extra_env: Optional[Dict[str, str]] = None,
        check: bool = False,
    ) -> ProcessResult:
        """
        Execute ``command`` and return a ProcessResult.

        Parameters
        ----------
        command:
            List of strings.  **Must be a list** — passing a bare string raises TypeError.
        timeout_s:
            Per-call timeout override; falls back to the runner's default.
        check:
            If True, raise ProcessError (or ProcessTimeoutError) on failure.
        """
        if isinstance(command, str):
            raise TypeError(
                "command must be a list[str], not a bare string.  "
                "Bare strings are rejected to prevent shell injection."
            )
        if not command:
            raise ValueError("command list is empty")

        effective_timeout = timeout_s if timeout_s is not None else self._default_timeout_s
        effective_cwd = cwd or self._cwd

        import os
        env = None
        merged_extra = {**self._extra_env, **(extra_env or {})}
        if merged_extra:
            env = {**os.environ, **merged_extra}

        start = time.monotonic()
        timed_out = False

        try:
            proc = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=effective_cwd,
                env=env,
                shell=False,  # never shell=True
            )
            try:
                stdout_bytes, stderr_bytes = proc.communicate(timeout=effective_timeout)
                returncode = proc.returncode
            except subprocess.TimeoutExpired:
                _terminate_tree(proc)
                try:
                    stdout_bytes, stderr_bytes = proc.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    # Um neto ainda segura o pipe; nao travar para sempre
                    # justamente no caminho de timeout.
                    proc.kill()
                    try:
                        stdout_bytes, stderr_bytes = proc.communicate(timeout=10)
                    except subprocess.TimeoutExpired:
                        stdout_bytes, stderr_bytes = b"", b""
                returncode = proc.returncode if proc.returncode is not None else -1
                timed_out = True

        except FileNotFoundError as exc:
            elapsed = time.monotonic() - start
            raise ProcessError(
                ProcessResult(
                    command=tuple(command),
                    returncode=-1,
                    stdout="",
                    stderr=str(exc),
                    elapsed_s=elapsed,
                    timed_out=False,
                )
            ) from exc

        elapsed = time.monotonic() - start

        result = ProcessResult(
            command=tuple(command),
            returncode=returncode,
            stdout=stdout_bytes.decode("utf-8", errors="replace").rstrip("\r\n"),
            stderr=stderr_bytes.decode("utf-8", errors="replace").rstrip("\r\n"),
            elapsed_s=elapsed,
            timed_out=timed_out,
        )

        if check:
            if timed_out:
                raise ProcessTimeoutError(result)
            if returncode != 0:
                raise ProcessError(result)

        return result
