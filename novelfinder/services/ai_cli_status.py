from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

HOME = Path.home()
CLAUDE_EXE = HOME / ".local" / "bin" / "claude.exe"
CODEX_CMD = HOME / "AppData" / "Roaming" / "npm" / "codex.cmd"
GEMINI_CMD = HOME / "AppData" / "Roaming" / "npm" / "gemini.cmd"
CODEX_HOME = HOME / ".codex-nf"


def passive_cli_status() -> dict[str, Any]:
    gemini_oauth = HOME / ".gemini" / "oauth_creds.json"
    return {
        "claude": {
            "installed": CLAUDE_EXE.is_file(),
            "path": str(CLAUDE_EXE),
            "auth": "on_demand",
        },
        "codex": {
            "installed": CODEX_CMD.is_file(),
            "path": str(CODEX_CMD),
            "cloud_authenticated": bool(os.environ.get("OPENAI_API_KEY") or (CODEX_HOME / "auth.json").is_file()),
            "local_profile_ready": (CODEX_HOME / "ollama-launch.config.toml").is_file(),
        },
        "gemini": {
            "installed": GEMINI_CMD.is_file(),
            "path": str(GEMINI_CMD),
            "cloud_authenticated": bool(
                os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or gemini_oauth.is_file()
            ),
        },
    }


def _run(args: list[str], *, env: dict[str, str] | None = None, timeout: int = 8) -> subprocess.CompletedProcess[str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=flags,
        env=env,
    )


def probe_cli_status() -> dict[str, Any]:
    status = passive_cli_status()
    if status["claude"]["installed"]:
        try:
            proc = _run([str(CLAUDE_EXE), "auth", "status"])
            payload = json.loads(proc.stdout or "{}")
            status["claude"]["cloud_authenticated"] = bool(payload.get("loggedIn"))
            status["claude"]["auth_method"] = str(payload.get("authMethod") or "none")
        except Exception as exc:
            status["claude"]["cloud_authenticated"] = False
            status["claude"]["probe_error"] = f"{type(exc).__name__}:{exc}"[:200]
    if status["codex"]["installed"]:
        try:
            env = dict(os.environ)
            env["CODEX_HOME"] = str(CODEX_HOME)
            proc = _run([str(CODEX_CMD), "login", "status"], env=env)
            combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).casefold()
            status["codex"]["cloud_authenticated"] = "not logged in" not in combined and proc.returncode == 0
        except Exception as exc:
            status["codex"]["probe_error"] = f"{type(exc).__name__}:{exc}"[:200]
    return status
